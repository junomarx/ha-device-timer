"""Timer bookkeeping: discovery, persistence, scheduling and firing."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, time, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_STATE_CHANGED, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import (
    CALLBACK_TYPE,
    Context,
    Event,
    EventStateChangedData,
    HomeAssistant,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import (
    async_track_point_in_utc_time,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.helpers.sun import get_astral_event_date
from homeassistant.util import dt as dt_util

from .const import (
    ACTION_OFF,
    ACTION_ON,
    ACTION_TOGGLE,
    ACTIONS,
    CONF_CANCEL_ON_MANUAL,
    CONF_CATCH_UP_MINUTES,
    CONF_DOMAINS,
    CONF_EXCLUDE_INTEGRATIONS,
    CONF_EXCLUDE_LABEL,
    DEFAULT_ACTION,
    DEFAULT_CANCEL_ON_MANUAL,
    DEFAULT_CATCH_UP_MINUTES,
    DEFAULT_DOMAINS,
    DOMAIN,
    OFF_STATES,
    REPEAT_CUSTOM,
    REPEAT_DAYS,
    REPEAT_ONCE,
    REPEATS,
    STORAGE_VERSION,
    signal_helpers,
    signal_update,
)
from .schedule import (
    RANDOM_MODES,
    RANDOM_OFF,
    WindowSpec,
    concrete_windows,
    edges,
    parse_schedule_text,
    randomize,
    specs_from_schedule_helper,
)
from .parser import (
    KIND_CANCEL,
    KIND_CLOCK,
    KIND_RELATIVE,
    KIND_SUN,
    ParseError,
    parse_timer_text,
)

_LOGGER = logging.getLogger(__name__)


# --------------------------------------------------------------------------
# Discovery
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Target:
    """An entity that gets timer controls."""

    reg_id: str  # entity registry id (stable across entity_id renames)
    entity_id: str
    device_id: str
    prefix: str | None  # set when a device has more than one target


def entity_qualifies(
    hass: HomeAssistant, entry: er.RegistryEntry, options: dict[str, Any]
) -> bool:
    """Return True if the entity should get timer controls."""
    if entry.platform == DOMAIN:
        return False
    if entry.domain not in options.get(CONF_DOMAINS, DEFAULT_DOMAINS):
        return False
    if entry.platform in options.get(CONF_EXCLUDE_INTEGRATIONS, []):
        return False
    if entry.device_id is None or entry.disabled_by or entry.hidden_by:
        return False
    if entry.entity_category is not None:
        return False
    device = dr.async_get(hass).async_get(entry.device_id)
    if device is None or device.disabled_by:
        return False
    if label := options.get(CONF_EXCLUDE_LABEL):
        if label in entry.labels or label in device.labels:
            return False
    return True


def _entity_display_name(entry: er.RegistryEntry) -> str:
    name = entry.name or entry.original_name
    if name:
        return name
    if entry.has_entity_name:
        # main feature of the device (named after the device) -> use the type
        return entry.domain.replace("_", " ").capitalize()
    return entry.entity_id.split(".", 1)[1].replace("_", " ").capitalize()


@callback
def async_discover_targets(
    hass: HomeAssistant, options: dict[str, Any]
) -> dict[str, Target]:
    """Find every entity that should get timer controls."""
    ent_reg = er.async_get(hass)
    found = [e for e in ent_reg.entities.values() if entity_qualifies(hass, e, options)]
    per_device: dict[str, int] = {}
    for e in found:
        per_device[e.device_id] = per_device.get(e.device_id, 0) + 1  # type: ignore[index]
    targets: dict[str, Target] = {}
    for e in found:
        assert e.device_id
        prefix = _entity_display_name(e) if per_device[e.device_id] > 1 else None
        targets[e.id] = Target(e.id, e.entity_id, e.device_id, prefix)
    return targets


# --------------------------------------------------------------------------
# Timer state
# --------------------------------------------------------------------------


def _empty_timer() -> dict[str, Any]:
    return {
        "action": DEFAULT_ACTION,
        "repeat": REPEAT_ONCE,
        "days": None,
        "spec": "",
        "kind": None,
        "clock": None,
        "sun_event": None,
        "sun_offset": 0,
        "next_run": None,
        # schedule part
        "schedule_spec": "",
        "schedule": None,
        "helper": None,
        "random": RANDOM_OFF,
        "last_edge": None,
    }


def _validation_error(key: str, **placeholders: str) -> ServiceValidationError:
    return ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders or None,
    )


HELPER_REFRESH = timedelta(minutes=15)
EDGE_GRACE = timedelta(seconds=60)
# State changes this soon after one of our own commands are not "by hand".
OWN_COMMAND_WINDOW = timedelta(seconds=30)


@callback
def _is_schedule_entity(event_data: EventStateChangedData) -> bool:
    return event_data["entity_id"].startswith("schedule.")


class TimerManager:
    """Owns all timers of one config entry."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, targets: dict[str, Target]
    ) -> None:
        """Initialise."""
        self.hass = hass
        self.entry = entry
        self.targets = targets
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}"
        )
        self._data: dict[str, dict[str, Any]] = {}
        self._unsub_fire: dict[str, CALLBACK_TYPE] = {}
        self._unsubs: list[Callable[[], None]] = []
        self._context = Context()
        self._helper_specs: dict[str, list[WindowSpec]] = {}
        self._unsub_edge: dict[str, CALLBACK_TYPE] = {}
        self._next_edge: dict[str, tuple[datetime, bool]] = {}
        self._by_entity_id = {t.entity_id: t for t in targets.values()}
        self._own_commands: dict[str, datetime] = {}
        self._stopped = False

    # ---- options --------------------------------------------------------

    @property
    def _catch_up(self) -> timedelta:
        return timedelta(
            minutes=self.entry.options.get(
                CONF_CATCH_UP_MINUTES, DEFAULT_CATCH_UP_MINUTES
            )
        )

    @property
    def _cancel_on_manual(self) -> bool:
        return self.entry.options.get(CONF_CANCEL_ON_MANUAL, DEFAULT_CANCEL_ON_MANUAL)

    # ---- lifecycle ------------------------------------------------------

    async def async_load(self) -> None:
        """Load stored timers and drop ones whose entity no longer exists."""
        stored = await self._store.async_load() or {}
        ent_reg = er.async_get(self.hass)
        self._data = {
            reg_id: {**_empty_timer(), **timer}
            for reg_id, timer in stored.get("timers", {}).items()
            if ent_reg.entities.get_entry(reg_id) is not None
        }

    @callback
    def async_start(self) -> None:
        """Schedule pending timers and start listening."""
        now = dt_util.utcnow()
        missed: list[str] = []
        for reg_id in self.targets:
            next_run = self._next_run(reg_id)
            if next_run is None:
                continue
            if next_run > now:
                self._schedule(reg_id)
            else:
                missed.append(reg_id)

        if missed:

            @callback
            def _handle_missed(_hass: HomeAssistant) -> None:
                self.hass.async_create_task(self._async_handle_missed(missed))

            self._unsubs.append(async_at_started(self.hass, _handle_missed))

        # Schedules are planned once HA has started: helpers must be loaded,
        # and a step that is due must not be sent to a device that isn't yet.
        @callback
        def _start_schedules(_hass: HomeAssistant) -> None:
            self.hass.async_create_task(self._async_start_schedules())

        self._unsubs.append(async_at_started(self.hass, _start_schedules))
        self._unsubs.append(
            self.hass.bus.async_listen(
                EVENT_STATE_CHANGED,
                self._async_schedule_entity_changed,
                event_filter=_is_schedule_entity,
            )
        )
        self._unsubs.append(
            async_track_time_interval(
                self.hass, self._async_refresh_schedules, HELPER_REFRESH
            )
        )

        if self.targets:
            self._unsubs.append(
                async_track_state_change_event(
                    self.hass,
                    [t.entity_id for t in self.targets.values()],
                    self._async_state_changed,
                )
            )

    @callback
    def async_stop(self) -> None:
        """Stop everything."""
        self._stopped = True
        for unsub in self._unsub_fire.values():
            unsub()
        self._unsub_fire.clear()
        for unsub in self._unsub_edge.values():
            unsub()
        self._unsub_edge.clear()
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()

    async def _async_handle_missed(self, reg_ids: list[str]) -> None:
        if self._stopped:
            return
        now = dt_util.utcnow()
        for reg_id in reg_ids:
            next_run = self._next_run(reg_id)
            if next_run is None or next_run > now:
                continue
            target = self.targets.get(reg_id)
            late = now - next_run
            if self._catch_up > timedelta(0) and late <= self._catch_up:
                _LOGGER.info(
                    "Running timer for %s that was due while Home Assistant was down",
                    target.entity_id if target else reg_id,
                )
                await self._async_fire(reg_id)
                continue
            timer = self._data[reg_id]
            _LOGGER.warning(
                "Skipped timer for %s: it was due %s ago while Home Assistant was down",
                target.entity_id if target else reg_id,
                late,
            )
            if timer["repeat"] == REPEAT_ONCE:
                self._clear(reg_id)
            else:
                self._reschedule_repeat(reg_id, now)
            self._notify(reg_id)
        await self._async_save()

    # ---- public API -----------------------------------------------------

    def get(self, reg_id: str) -> dict[str, Any]:
        """Timer data for a target (defaults when none stored)."""
        return self._data.get(reg_id) or _empty_timer()

    def next_run(self, reg_id: str) -> datetime | None:
        """Next fire time."""
        return self._next_run(reg_id)

    def schedule_next(self, reg_id: str) -> tuple[datetime, bool] | None:
        """Next schedule edge as (time, turn_on?)."""
        return self._next_edge.get(reg_id)

    def next_event(self, reg_id: str) -> tuple[datetime, str, str] | None:
        """Soonest upcoming action from timer or schedule: (time, action, source)."""
        candidates: list[tuple[datetime, str, str]] = []
        if (run := self._next_run(reg_id)) is not None:
            candidates.append((run, self.get(reg_id)["action"], "timer"))
        if (edge := self._next_edge.get(reg_id)) is not None:
            candidates.append(
                (edge[0], ACTION_ON if edge[1] else ACTION_OFF, "schedule")
            )
        return min(candidates, key=lambda c: c[0]) if candidates else None

    def target_for_entity_id(self, entity_id: str) -> Target | None:
        """Look up a target by its current entity_id."""
        return self._by_entity_id.get(entity_id)

    async def async_set_text(
        self, reg_id: str, text: str, action: str | None = None
    ) -> None:
        """Arm (or cancel) a timer from free text."""
        try:
            parsed = parse_timer_text(text)
        except ParseError as err:
            raise _validation_error(err.key, **err.placeholders) from err

        if parsed.kind == KIND_CANCEL:
            await self.async_cancel(reg_id)
            return

        timer = self._data.setdefault(reg_id, _empty_timer())
        new = dict(timer)
        if parsed.action or action:
            new["action"] = action or parsed.action

        now = dt_util.utcnow()
        new["spec"] = text.strip()[:64]
        new["kind"] = parsed.kind
        new["clock"] = None
        new["sun_event"] = None
        new["sun_offset"] = 0

        if parsed.kind == KIND_RELATIVE:
            assert parsed.delta is not None
            new["repeat"] = REPEAT_ONCE
            new["days"] = None
            new["next_run"] = (now + parsed.delta).isoformat()
        else:
            if parsed.kind == KIND_CLOCK:
                assert parsed.clock is not None
                new["clock"] = parsed.clock.strftime("%H:%M")
            else:
                new["sun_event"] = parsed.sun_event
                new["sun_offset"] = int(parsed.sun_offset.total_seconds())

            if parsed.repeat is not None:
                new["repeat"] = parsed.repeat
                new["days"] = sorted(parsed.days) if parsed.days else None
            elif new["repeat"] == REPEAT_CUSTOM and not new["days"]:
                new["repeat"] = REPEAT_ONCE
            # else: keep the repeat setting from the select (and its days)

            first_day_offset = 1 if parsed.tomorrow else 0
            nxt = self._compute_next(new, now, first_day_offset)
            if nxt is None:
                raise _validation_error("no_next_run", text=text.strip())
            new["next_run"] = nxt.isoformat()
            if parsed.tomorrow:
                # "tomorrow" stops being true at midnight: show the day instead
                new["spec"] = (
                    f"{new['spec']} ({dt_util.as_local(nxt).strftime('%a %d.%m.')})"
                )[:64]

        self._data[reg_id] = new
        self._schedule(reg_id)
        await self._async_save()
        self._notify(reg_id)

    async def async_set_action(self, reg_id: str, action: str) -> None:
        """Change what the timer does."""
        if action not in ACTIONS:
            raise _validation_error("invalid_action", action=action)
        self._data.setdefault(reg_id, _empty_timer())["action"] = action
        await self._async_save()
        self._notify(reg_id)

    async def async_set_repeat(self, reg_id: str, repeat: str) -> None:
        """Change how the timer repeats."""
        if repeat not in REPEATS:
            raise _validation_error("invalid_repeat", repeat=repeat)
        timer = self._data.setdefault(reg_id, _empty_timer())
        armed = timer["next_run"] is not None

        if repeat == REPEAT_CUSTOM and not timer["days"]:
            raise _validation_error("custom_needs_days")
        if armed and timer["kind"] == KIND_RELATIVE and repeat != REPEAT_ONCE:
            raise _validation_error("relative_repeat_select")

        timer["repeat"] = repeat
        if repeat != REPEAT_CUSTOM and repeat != REPEAT_ONCE:
            timer["days"] = None
        if armed and timer["kind"] in (KIND_CLOCK, KIND_SUN):
            nxt = self._compute_next(timer, dt_util.utcnow(), 0)
            if nxt is None:
                self._clear(reg_id)
            else:
                timer["next_run"] = nxt.isoformat()
                self._schedule(reg_id)
        await self._async_save()
        self._notify(reg_id)

    async def async_cancel(self, reg_id: str) -> None:
        """Cancel a pending timer."""
        if reg_id in self._data:
            self._clear(reg_id)
            await self._async_save()
        self._notify(reg_id)

    # ---- schedule API -----------------------------------------------------

    async def async_set_schedule_text(self, reg_id: str, text: str) -> None:
        """Set (or clear) the window schedule."""
        try:
            specs = parse_schedule_text(text)
        except ParseError as err:
            raise _validation_error(err.key, **err.placeholders) from err
        timer = self._data.setdefault(reg_id, _empty_timer())
        timer["schedule"] = specs
        timer["schedule_spec"] = text.strip()[:255] if specs else ""
        timer["last_edge"] = dt_util.utcnow().isoformat()
        self._plan(reg_id)
        await self._async_save()
        self._notify(reg_id)

    async def async_set_helper(self, reg_id: str, helper: str | None) -> None:
        """Follow a Schedule helper (None = stop following)."""
        if helper is not None and (
            not helper.startswith("schedule.") or self.hass.states.get(helper) is None
        ):
            raise _validation_error("invalid_helper", helper=helper)
        timer = self._data.setdefault(reg_id, _empty_timer())
        timer["helper"] = helper
        timer["last_edge"] = dt_util.utcnow().isoformat()
        if helper:
            await self._async_fetch_helper(helper)
        self._plan(reg_id)
        await self._async_save()
        self._notify(reg_id)

    async def async_set_random(self, reg_id: str, mode: str) -> None:
        """Change the random mode of the schedule."""
        if mode not in RANDOM_MODES:
            raise _validation_error("invalid_random", mode=mode)
        timer = self._data.setdefault(reg_id, _empty_timer())
        timer["random"] = mode
        timer["last_edge"] = dt_util.utcnow().isoformat()
        self._plan(reg_id)
        await self._async_save()
        self._notify(reg_id)

    def schedule_helpers(self) -> list[str]:
        """Entity ids of all Schedule helpers."""
        return sorted(self.hass.states.async_entity_ids("schedule"))

    # ---- schedule internals --------------------------------------------------

    @staticmethod
    def _has_schedule(timer: dict[str, Any] | None) -> bool:
        return bool(timer and (timer["schedule"] or timer["helper"]))

    async def _async_fetch_helper(self, helper: str) -> None:
        if self.hass.states.get(helper) is None:
            # Helper deleted (or not loaded yet): don't keep following a
            # stale copy of it.
            if self._helper_specs.pop(helper, None) is not None:
                _LOGGER.warning("Schedule helper %s is gone; not following it", helper)
            return
        try:
            resp = await self.hass.services.async_call(
                "schedule",
                "get_schedule",
                {"entity_id": helper},
                blocking=True,
                return_response=True,
            )
            self._helper_specs[helper] = specs_from_schedule_helper(resp[helper])
        except Exception as err:  # noqa: BLE001
            _LOGGER.warning("Could not read schedule helper %s: %s", helper, err)
            _LOGGER.debug("Details", exc_info=True)

    def _followed_helpers(self) -> set[str]:
        return {
            t["helper"]
            for reg_id, t in self._data.items()
            if t["helper"] and reg_id in self.targets
        }

    def _edges(self, reg_id: str, now: datetime) -> list[tuple[datetime, bool]]:
        timer = self._data[reg_id]
        specs: list[WindowSpec] = list(timer["schedule"] or [])
        if timer["helper"]:
            specs += self._helper_specs.get(timer["helper"], [])
        if not specs:
            return []
        tz = dt_util.get_default_time_zone()
        today = dt_util.as_local(now).date()
        first, last = today - timedelta(days=2), today + timedelta(days=9)
        windows = concrete_windows(
            specs,
            first,
            last,
            tz,
            lambda event, day: get_astral_event_date(self.hass, event, day),
        )
        # Windows that run into the edges of the planning range (e.g. "0-24
        # daily" merges into one long block) would produce on/off steps at the
        # range boundaries that aren't real. Only keep steps well inside it.
        lo = dt_util.as_utc(datetime.combine(first, time(0, 0), tzinfo=tz))
        hi = dt_util.as_utc(datetime.combine(last, time(0, 0), tzinfo=tz))
        return [
            (t, on)
            for t, on in edges(randomize(windows, timer["random"], reg_id))
            if lo < t < hi
        ]

    @callback
    def _plan(self, reg_id: str) -> None:
        """Arm a timer for the next schedule edge."""
        if unsub := self._unsub_edge.pop(reg_id, None):
            unsub()
        self._next_edge.pop(reg_id, None)
        timer = self._data.get(reg_id)
        if reg_id not in self.targets or not self._has_schedule(timer):
            return
        now = dt_util.utcnow()
        assert timer is not None
        last = dt_util.parse_datetime(timer["last_edge"]) if timer["last_edge"] else None
        # An edge that is due right now but not yet run must not be skipped,
        # e.g. when the followed helper flips a moment before our own timer.
        floor = now - EDGE_GRACE
        if last is not None and last > floor:
            floor = last
        try:
            all_edges = self._edges(reg_id, now)
        except Exception:  # noqa: BLE001 - a bad schedule must not break others
            _LOGGER.exception("Could not plan the schedule of %s", reg_id)
            return
        nxt = next(((t, on) for t, on in all_edges if t > floor), None)
        if nxt is None:
            return
        self._next_edge[reg_id] = nxt
        if nxt[0] <= now:  # due already: run it now
            self.hass.async_create_task(self._async_edge(reg_id, nxt[0], nxt[1]))
            return

        @callback
        def _fire(_now: datetime) -> None:
            self._unsub_edge.pop(reg_id, None)
            self.hass.async_create_task(self._async_edge(reg_id, nxt[0], nxt[1]))

        self._unsub_edge[reg_id] = async_track_point_in_utc_time(
            self.hass, _fire, nxt[0]
        )

    async def _async_edge(self, reg_id: str, when: datetime, turn_on: bool) -> None:
        timer = self._data.get(reg_id)
        if self._stopped or not self._has_schedule(timer):
            return
        assert timer is not None
        if timer["helper"]:
            await self._async_fetch_helper(timer["helper"])
        still_there = any(
            abs((t - when).total_seconds()) < 2 and on == turn_on
            for t, on in self._edges(reg_id, dt_util.utcnow())
        )
        last = dt_util.parse_datetime(timer["last_edge"]) if timer["last_edge"] else None
        run = still_there and (last is None or when > last)
        if run:
            timer["last_edge"] = when.isoformat()
        self._plan(reg_id)
        await self._async_save()
        self._notify(reg_id)
        if run:
            await self._async_run_action(reg_id, ACTION_ON if turn_on else ACTION_OFF)

    async def _async_start_schedules(self) -> None:
        if self._stopped:
            return
        for helper in self._followed_helpers():
            await self._async_fetch_helper(helper)
        now = dt_util.utcnow()
        for reg_id in self.targets:
            timer = self._data.get(reg_id)
            if not self._has_schedule(timer):
                continue
            assert timer is not None
            self._plan(reg_id)
            self._notify(reg_id)
            # catch up on an edge missed while Home Assistant was down
            past = [(t, on) for t, on in self._edges(reg_id, now) if t <= now]
            if not past:
                continue
            when, turn_on = past[-1]
            last = (
                dt_util.parse_datetime(timer["last_edge"]) if timer["last_edge"] else None
            )
            if last is not None and when <= last:
                continue
            timer["last_edge"] = when.isoformat()
            if self._catch_up > timedelta(0) and now - when <= self._catch_up:
                _LOGGER.info(
                    "Running schedule step for %s missed while Home Assistant was down",
                    self.targets[reg_id].entity_id,
                )
                await self._async_run_action(
                    reg_id, ACTION_ON if turn_on else ACTION_OFF
                )
        await self._async_save()

    async def _async_refresh_schedules(self, _now: datetime | None = None) -> None:
        """Re-read helpers (edits don't always change their state) and re-plan.

        Re-planning regularly also picks up time zone changes and keeps the
        planning horizon moving for schedules with long gaps.
        """
        if self._stopped:
            return
        for helper in self._followed_helpers():
            await self._async_fetch_helper(helper)
        for reg_id in self.targets:
            if self._has_schedule(self._data.get(reg_id)):
                self._plan(reg_id)
                self._notify(reg_id)

    @callback
    def _async_schedule_entity_changed(self, event: Event[EventStateChangedData]) -> None:
        entity_id = event.data["entity_id"]
        if event.data["old_state"] is None or event.data["new_state"] is None:
            # a helper was added or removed: refresh the dropdowns
            async_dispatcher_send(self.hass, signal_helpers(self.entry.entry_id))
        if entity_id not in self._followed_helpers():
            return

        async def _refresh() -> None:
            await self._async_fetch_helper(entity_id)
            for reg_id, timer in self._data.items():
                if timer["helper"] == entity_id:
                    self._plan(reg_id)
                    self._notify(reg_id)

        self.hass.async_create_task(_refresh())

    # ---- internals ------------------------------------------------------

    def _next_run(self, reg_id: str) -> datetime | None:
        timer = self._data.get(reg_id)
        if not timer or not timer["next_run"]:
            return None
        return dt_util.parse_datetime(timer["next_run"])

    def _allowed_days(self, timer: dict[str, Any]) -> frozenset[int]:
        repeat = timer["repeat"]
        if repeat in REPEAT_DAYS:
            return REPEAT_DAYS[repeat]
        if timer["days"]:
            return frozenset(timer["days"])
        return frozenset(range(7))

    def _compute_next(
        self, timer: dict[str, Any], after: datetime, first_day_offset: int
    ) -> datetime | None:
        """Next occurrence of a clock/sun timer strictly after `after`."""
        allowed = self._allowed_days(timer)
        tz = dt_util.get_default_time_zone()
        today = dt_util.as_local(after).date()
        for offset in range(first_day_offset, first_day_offset + 9):
            day = today + timedelta(days=offset)
            if day.weekday() not in allowed:
                continue
            if timer["kind"] == KIND_CLOCK:
                hour, minute = (int(x) for x in timer["clock"].split(":"))
                candidate = datetime.combine(day, time(hour, minute), tzinfo=tz)
            else:
                event = get_astral_event_date(self.hass, timer["sun_event"], day)
                if event is None:  # polar day/night
                    continue
                candidate = event + timedelta(seconds=timer["sun_offset"])
            candidate = dt_util.as_utc(candidate)
            if candidate > after:
                return candidate
        return None

    @callback
    def _schedule(self, reg_id: str) -> None:
        if unsub := self._unsub_fire.pop(reg_id, None):
            unsub()
        next_run = self._next_run(reg_id)
        if next_run is None or reg_id not in self.targets:
            return

        @callback
        def _fire(_now: datetime) -> None:
            self._unsub_fire.pop(reg_id, None)
            self.hass.async_create_task(self._async_fire(reg_id))

        self._unsub_fire[reg_id] = async_track_point_in_utc_time(
            self.hass, _fire, next_run
        )

    @callback
    def _clear(self, reg_id: str) -> None:
        if unsub := self._unsub_fire.pop(reg_id, None):
            unsub()
        timer = self._data.get(reg_id)
        if timer is None:
            return
        timer.update(
            spec="", kind=None, clock=None, sun_event=None, sun_offset=0, next_run=None
        )
        if timer["repeat"] == REPEAT_ONCE:
            timer["days"] = None

    @callback
    def _reschedule_repeat(self, reg_id: str, after: datetime) -> None:
        timer = self._data[reg_id]
        nxt = self._compute_next(timer, after + timedelta(seconds=1), 0)
        if nxt is None:
            self._clear(reg_id)
            return
        timer["next_run"] = nxt.isoformat()
        self._schedule(reg_id)

    async def _async_fire(self, reg_id: str) -> None:
        target = self.targets.get(reg_id)
        timer = self._data.get(reg_id)
        if self._stopped or target is None or timer is None or not timer["next_run"]:
            return
        action = timer["action"]

        # Update our own state first, so the manual-change listener never
        # sees a pending timer while our own command is being executed.
        if timer["repeat"] == REPEAT_ONCE:
            self._clear(reg_id)
        else:
            self._reschedule_repeat(reg_id, dt_util.utcnow())
        await self._async_save()
        self._notify(reg_id)

        await self._async_run_action(reg_id, action)

    async def _async_run_action(self, reg_id: str, action: str) -> None:
        if self._stopped:
            return
        target = self.targets[reg_id]
        entity_id = self._current_entity_id(reg_id) or target.entity_id
        _LOGGER.debug("Running %s on %s", action, entity_id)
        self._own_commands[target.entity_id] = dt_util.utcnow()
        try:
            await self.hass.services.async_call(
                "homeassistant",
                action,
                {"entity_id": entity_id},
                blocking=True,
                context=Context(parent_id=self._context.id),
            )
        except Exception:  # noqa: BLE001 - never let one failure kill the manager
            _LOGGER.exception("Timer for %s could not run %s", entity_id, action)

    def _current_entity_id(self, reg_id: str) -> str | None:
        entry = er.async_get(self.hass).entities.get_entry(reg_id)
        return entry.entity_id if entry else None

    @callback
    def _async_state_changed(self, event: Event[EventStateChangedData]) -> None:
        """Cancel a one-time timer if someone already did its job by hand."""
        if not self._cancel_on_manual:
            return
        old, new = event.data["old_state"], event.data["new_state"]
        if old is None or new is None or old.state == new.state:
            return
        invalid = (STATE_UNAVAILABLE, STATE_UNKNOWN)
        if old.state in invalid or new.state in invalid:
            return
        target = self.target_for_entity_id(event.data["entity_id"])
        if target is None:
            return
        own = self._own_commands.get(target.entity_id)
        if own is not None and dt_util.utcnow() - own <= OWN_COMMAND_WINDOW:
            # caused by our own schedule/timer, not by hand
            return
        timer = self._data.get(target.reg_id)
        if (
            timer is None
            or not timer["next_run"]
            or timer["repeat"] != REPEAT_ONCE
            or timer["action"] == ACTION_TOGGLE
        ):
            return
        was_off, now_off = old.state in OFF_STATES, new.state in OFF_STATES
        reached = (timer["action"] == ACTION_OFF and not was_off and now_off) or (
            timer["action"] == ACTION_ON and was_off and not now_off
        )
        if not reached:
            return
        _LOGGER.debug(
            "%s was switched by hand; cancelling its pending timer", target.entity_id
        )
        self._clear(target.reg_id)
        self.hass.async_create_task(self._async_save())
        self._notify(target.reg_id)

    async def _async_save(self) -> None:
        await self._store.async_save({"timers": self._data})

    @callback
    def _notify(self, reg_id: str) -> None:
        async_dispatcher_send(self.hass, signal_update(self.entry.entry_id, reg_id))
