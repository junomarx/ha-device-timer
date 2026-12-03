# Device Timer for Home Assistant

An addon for a feature I've long felt was missing from Home Assistant: easily set a timer for a device. No hardcoded automations, helpers or dashboard cards needed. Inspired by sfox38/time_off.

Either open a light, switch, fan, media player or climate device, its **Configuration** section has a **Timer** field. Or simply click the three-dot icon at the top right of the app/page and search for `<device name>`, followed by the word "timer" to show all timer-related settings. Type something like `4h`, `off 30m`, `on 23:15` or `on 07:00 mon-fri` and press Enter. 

Works with any integration: Zigbee2MQTT, Tasmota, MQTT discovery, ESPHome, Hue, Shelly, Matter and so on.

| Entity | What it does |
|---|---|
| **Timer** (text) | Type when it should happen. Clear it (or type `cancel`) to cancel. |
| **Timer action** (select) | Turn on / Turn off / Toggle. You can also set it inside the Timer text (`on 7:00`). |
| **Timer repeat** (select) | Once / Daily / Weekdays / Weekends / Custom days |
| **Cancel timer** (button) | Cancels the pending timer. |
| **Timer next run** (sensor) | When it fires next ("in 3 hours"). It sits in the Sensors section. |

If a device has several matching entities (for example a power strip), each one gets its own set: "Outlet 1 timer", "Outlet 2 timer" and so on.

## What you can type

| Type this | Meaning |
|---|---|
| `4h`, `1h30m`, `90` (= minutes), `in 20 min`, `in 1:30`, `45s`, `2 tage` | countdown from now (always one-time) |
| `23:15`, `23.15`, `7pm`, `um 7 uhr`, `at 6` | next time the clock shows that time |
| `tomorrow 06:00` / `morgen 6:00` | that time tomorrow |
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

## Behaviour

- **Survives restarts.** Timers are saved. If one comes due while HA is down, it still runs on startup if it's at most *N* minutes late (default 30, configurable). Otherwise it's skipped and logged.
- **Manual override.** If you have `off in 2h` and you turn the lamp off yourself, the timer is dropped. You can switch this off in the options. Repeating timers are never dropped this way.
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
