# Device Timer for Home Assistant

An addon for a feature I've long felt was missing from Home Assistant: easily set a timer for a device. No hardcoded automations, helpers or dashboard cards needed. Inspired by sfox38/time_off.

Either open a light, switch, fan, media player or climate device, its **Configuration** section has a **Timer** field. Or simply click the three-dot icon at the top right of the app/page and search for `<device name>`, followed by the word "timer" to show all timer-related settings. Type something like `4h`, `off 30m`, `on 23:15` or `on 07:00 mon-fri` and press Enter. 

Works with any integration: Zigbee2MQTT, Tasmota, MQTT discovery, ESPHome, Hue, Shelly, Matter and so on.

## What you get on each device

Every entity is named **<device> timer …**, so searching for `lamp timer` (press `e` or Cmd/Ctrl+K anywhere in HA) finds all of them.

| Entity | What it does |
|---|---|
| **Timer** (text) | One-off or repeating timer. Type when it should happen. Clear it (or type `cancel`) to cancel. |
| **Timer action** (select) | Turn on / Turn off / Toggle for the Timer. You can also set it inside the text (`on 7:00`). |
| **Timer repeat** (select) | Once / Daily / Weekdays / Weekends / Custom days for the Timer. |
| **Timer cancel** (button) | Cancels the pending Timer. |
| **Timer schedule** (text) | On/off windows, e.g. `8-10 14-16 mo-fr`. See [Schedules](#schedules). |
| **Timer schedule helper** (select) | Follow one of your Schedule helpers instead of (or as well as) typing a schedule. |
| **Timer random** (select) | Off / Shift ±15/30/60 min daily / Simulate presence. Applies to the schedule. |
| **Timer next run** (sensor) | What happens next and when, from either the Timer or the schedule. It sits in the Sensors section. |

If a device has several matching entities (for example a power strip), each one gets its own set: "Outlet 1 timer", "Outlet 2 timer schedule" and so on.

## What you can type

| Type this | Meaning |
|---|---|
| `4h`, `1h30m`, `1h30`, `90` (= minutes), `in 20 min`, `in 1:30`, `45s`, `2 tage` | countdown from now (always one-time) |
| `23:15`, `23.15`, `7pm`, `um 7 uhr`, `at 6` | next time the clock shows that time |
| `tomorrow 06:00` / `morgen 6:00` | that time tomorrow |
| `midnight`, `noon` / `mitternacht`, `mittag` | 00:00 / 12:00 |
| `sunset`, `sunrise+30m`, `sonnenuntergang -15m` | relative to the sun (uses your HA location) |
| `on …`, `off …`, `toggle …` (also `ein`/`an`, `aus`, `umschalten`) | also sets the action |
| `… daily`, `… weekdays`, `… weekends`, `täglich`, `werktags` | repeating |
| `07:00 mon wed fri`, `06:30 mo-fr`, `22:00 sa so` | repeat on those days |
| `07:00 fri once` | one time, on the next Friday |
| *(empty)*, `cancel`, `abbrechen` | cancel |

Examples: `off 2h`, `on 23:15`, `on sunset daily`, `off 23:30 mo-fr`, `ein um 6:45 sa so`.

Notes:

- A countdown (`4h`) is always one-time. Repeating timers need a clock time or the sun.
- If **Timer repeat** is already set to Daily/Weekdays/…, typing just a clock time (`08:00`) keeps that repeat.

## Schedules

The **Timer schedule** field takes on/off windows. The device is turned **on at the start** of every window and **off at the end**.

| Type this | Meaning |
|---|---|
| `8-16 daily` (or just `8-16`) | on 08:00, off 16:00, every day |
| `8-10 14-16` | on 8, off 10, on 14, off 16, every day |
| `8-10 14-16 mo-fr; sa 10-12` | weekdays twice, Saturdays once. Groups are separated by `;` or `,` |
| `mo, mi 8-10` | Mondays and Wednesdays (a group with only days hands them on to the next one) |
| `07:30-08:15 weekdays`, `von 7 bis 9 uhr werktags`, `7am-9:30pm weekends` | other ways to write it |
| `sunset-23:00`, `sunset-30m - 23:30`, `sonnenaufgang-8` | sun-based start or end |
| `22:00-06:00` | crosses midnight (clock times only: on a day where `16-sunset` would end before it starts, that day is skipped) |
| *(empty)*, `cancel` | no schedule |

**Follow a Schedule helper.** If you prefer HA's visual week editor, create a Schedule helper (Settings → Devices & services → Helpers → Create helper → Schedule). Then pick it in the device's **Timer schedule helper** dropdown. The device switches with the helper and follows any edits you make to it. One helper can drive many devices. If you also type a schedule, the two are combined.

**Only start and end are acted on.** The schedule never forces a state in between, so a schedule with no start or end at all (`0-24 daily`) never switches anything. If you switch the lamp off by hand at 9:00 inside an 8–10 window, it stays off until the next window starts. Setting a schedule in the middle of a window also does nothing until the next start or end.

**The one-off Timer still works on top.** `off 30m` during a scheduled window switches the device off in 30 minutes, and the schedule carries on at its next start or end.

### Random mode (holiday / anti-burglar)

Set **Timer random** to:

- **Shift ±15 / ±30 / ±60 min daily**: every start and end moves by a random amount up to that size, different every day. `18-23` might be 18:12–22:41 on Monday and 17:48–23:19 on Tuesday.
- **Simulate presence**: inside each window (which itself wobbles by up to ±15 min), the device goes on and off at random. It stays on for 20–90 min, then off for 5–40 min, repeating until the window ends. Every day's pattern is different. Good for a lamp at `17-23` while you're away.

The random times for each day are fixed in advance (seeded per device and day), so a restart doesn't reshuffle them. Two lamps with the same schedule get different patterns. The **Timer next run** sensor always shows the actual next time.

## Behaviour

- **Survives restarts.** Timers and schedules are saved. If a timer or schedule step came due while HA was down, it still runs on startup if it's at most *N* minutes late (default 30, configurable). Otherwise it's skipped and logged.
- **Manual override (Timer).** If you have `off in 2h` and you turn the lamp off yourself, the one-time timer is dropped. You can switch this off in the options. Repeating timers and schedules are never dropped this way.
- **Automatic.** New devices get timer controls a few seconds after they appear. Removed devices lose them.
- On/off is done with HA's own `homeassistant.turn_on/turn_off/toggle`. For covers, on = open.

## Options

*Settings → Devices & services → Device Timer → Configure*

- **Device types**: which kinds of entities get timers (default: lights, switches, fans, media players, climate, humidifiers).
- **Skip these integrations**: for integrations whose "switches" aren't real devices.
- **Skip devices/entities with this label**: put this label on anything that shouldn't get a timer.
- **Cancel a one-time timer when the device is switched by hand**
- **Run missed timers after a restart if late by at most** (minutes, 0 = never)

## Scripts, automations and voice

```yaml
action: device_timer.set
data:
  entity_id: light.living_room
  time: "off 45m"        # same syntax as the Timer field
---
action: device_timer.cancel
data:
  entity_id: light.living_room
---
action: device_timer.set_schedule
data:
  entity_id: light.living_room
  schedule: "8-10 14-16 mo-fr"   # "cancel" = clear
```

The Timer field is a normal `text` entity, so `text.set_value` on `text.<device>_timer` works too.

## Limitations

- Entities without a device don't get timers, because they have no device page to put the controls on. This includes YAML-defined MQTT entities without a `device:` block, and most helpers. `device_timer.set` only works on entities that have timer controls. Give such MQTT entities a `device:` block and a `unique_id`.
- Only "primary" entities are covered. Configuration/diagnostic switches (child lock, LED indicator, …) and hidden or disabled entities are ignored.
- Requires Home Assistant 2025.8 or newer.

## Installation (HACS)

1. HACS → ⋮ → **Custom repositories** → add this repo's URL, category **Integration**.
2. Download **Device Timer** and restart Home Assistant.
3. Settings → Devices & services → **Add integration** → *Device Timer*.

Manual install: copy `custom_components/device_timer` into your `/config/custom_components/` and restart.
