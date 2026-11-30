"""Timer bookkeeping: discovery, persistence, scheduling and firing."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, time, timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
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
    signal_update,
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
    }


def _validation_error(key: str, **placeholders: str) -> ServiceValidationError:
    return ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders or None,
    )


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
        for unsub in self._unsub_fire.values():
            unsub()
        self._unsub_fire.clear()
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()

    async def _async_handle_missed(self, reg_ids: list[str]) -> None:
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

    def target_for_entity_id(self, entity_id: str) -> Target | None:
        """Look up a target by its current entity_id."""
        for target in self.targets.values():
            if target.entity_id == entity_id:
                return target
        return None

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
        if target is None or timer is None or not timer["next_run"]:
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

        entity_id = self._current_entity_id(reg_id) or target.entity_id
        _LOGGER.debug("Timer fired: %s %s", action, entity_id)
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
