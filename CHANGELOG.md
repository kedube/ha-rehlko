# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## Unreleased

## [1.11] - 2026-12-05

### Added

- **Keep controller clocks set** option (off by default). A controller does not follow
  daylight saving time, so after a change its exercise runs an hour early or late until its
  clock is set again; it also drifts, and can come back from a power loss with its clock reset.
  With the option on, each generator's clock is set when the option is turned on, at a daily
  check (03:30, and at startup) when daylight saving time has started or ended or the last
  sync is a week old, and soon after the controller logs "Verify Date Time Setting" or returns
  from an hour or more offline. Never while the generator is offline, running, exercising or
  without utility power, nor within 90 minutes of an exercise; a blocked sync is tried at the
  next poll, automatic attempts are at least an hour apart, and three failures wait for the
  next daily check. The **Sync controller clock** button and action count as syncs. Each
  generator's last sync (when, why, the UTC offset then) is in the diagnostics under
  `clock_sync`.

## [1.10] - 2026-12-01

### Fixed

- The activity and alerts event entities report their own event type (`raised` or `cleared`
  for alerts, the entry's level for the activity log). The service's type of the entry
  replaced it, so automations that matched on `raised` or `cleared` never ran. That type is
  now in the `item_type` attribute; the bus events are unchanged.
- Sidebar panel: an action always goes to the generator it was made for. Switching generators
  (or a refresh dropping one) while a confirmation, an edit or a slow rename was under way
  could send a load-module or PIM setting to another generator. Dialogs now close when the
  selected generator changes, and the generator picker is locked while an action runs. The
  `set_peripheral_value` and `rename_peripheral` actions also refuse a setting the generator
  does not have, and a rename of a disconnected module's setting.
- **Energy produced** no longer grows while the generator is offline. The service repeats a
  controller's last readings while it is away, so a generator that lost its connection while
  running was counted at its last load for as long as it stayed offline.
- While a generator is offline, its live readings (voltages, load, engine and temperature
  readings, power source, running and the like) are unavailable instead of frozen at their
  last values, and it is polled at the standby interval. Cloud connection, status, last
  connected, maintenance and firmware stay available, and they, the activity, alerts and
  notification entities and the **Refresh** button no longer become unavailable when only the
  generator's own details fail to load.
- A generator that briefly drops off the account no longer loses its entities: its devices go
  only after it has been missing for three readings and an hour (three readings could come
  within half a minute of a change). One that comes back gets its entities again without a
  reload.
- The emergency stop no longer stays "engaged" after it is released. The newest notification
  being an emergency stop now counts only while the generator is not ready to run; before, it
  could block starting an exercise until some other notification arrived.
- Re-authentication is no longer a dead end when Rehlko stops accepting the app's built-in
  credentials: the form opens an **App credentials** section for the current ones. When the
  service refuses the API key itself (HTTP 403), a repair says so and what to do.
- **Runtime since maintenance** uses a state class that treats its reset to 0 at a service as
  a new cycle, so long-term statistics no longer show a large negative change.
- The device page and the firmware update entity now show the same installed firmware.
- Diagnostic catch-all sensors read times without an offset in the site's time zone, not UTC.
- Sidebar panel: a failed action shows one error, in your language, instead of Home
  Assistant's and the panel's own; connection problems are shown translated too. Its
  notification toggles work even when the matching switch is disabled or unavailable (they
  silently did nothing). It no longer stays on "Connecting…" if its first data cannot be
  built, no longer breaks on a malformed load-module or PIM setting, and no longer logs an
  error in the browser when left after the connection dropped. Screen readers announce its
  messages reliably, and its sidebar title follows a change of Home Assistant's language.
- One failing entity no longer stops new entities from being added, or the panel from
  updating, on Home Assistant versions that do not guard their listeners.

### Changed

- The panel's data stream no longer carries each account's email address or the account
  holder's name.
- The `get_notifications` action's `limit` goes up to 200, the most the integration keeps.
- Options take effect through the options flow's own reload, so re-authentication and
  Reconfigure no longer log a deprecation warning on newer Home Assistant. Device details
  are registered the way Home Assistant 2026.11 and later expect.

## [1.09] - 2026-11-20

### Fixed

- Load-module and PIM settings are unavailable while their module reports that it is not
  connected, as they already were in the sidebar panel. The service still lists a detached
  module's settings, so they appeared as switches that could be changed. The
  `set_peripheral_value` action now refuses such a change before anything is sent to Rehlko.

## [1.08] - 2026-11-19

### Changed

- The integration page's button for adding an account reads "Add account" instead of
  Home Assistant's default "Add hub".

## [1.07] - 2026-11-16

### Fixed

- An activity‑log entry or notification is announced even when its time is missing, cannot be
  read, or is older than everything already seen, as after a controller's clock was reset. Such
  entries were taken for old history and skipped without a trace. Only the older notifications
  that appear when **Notifications to fetch per generator** is raised are still kept quiet.
- An entry is no longer announced twice when the service lists it twice in one answer or
  writes its ID differently (`7.0` for `7`). Two entries without an ID that share a type and a
  time are now both announced.
- A feed that was empty when first read (a newly added generator, or a passing fault at the
  service) no longer announces up to 25 old entries when its history appears.
- With more than 400 entries in the activity log, old entries are no longer announced again
  when the service lists entries of the same time in another order, or deletes newer ones.
- Times without a UTC offset are read in Home Assistant's time zone when entries are put in
  order, as the sensors already read them.
- A damaged record of announced entries no longer makes every poll fail until the file is
  deleted. The unreadable part is dropped with a warning in the log, and the affected feeds
  start over without announcing what they already list.
- The record of announced entries is saved a second after it changes instead of ten, so a power
  cut just after a poll no longer repeats announcements at the next start. A generator that
  leaves the account has its record removed along with its devices.
- A generator name that is empty or longer than 64 characters no longer stops other entities
  and the sidebar panel from updating at every poll, while the integration still looked
  healthy. Actions that worked were reported as failed then, too. **Generator name** shows
  unknown for such a name. More generally, a value Home Assistant refuses for one entity is
  logged once and no longer holds up the others.
- An outage is announced (`utility_lost`, `generator_started`, `transferred_to_generator`)
  even when the poll before it could not read the generator, as when the home's router loses
  power with the utility. Power changes are now worked out from the last good reading.
- A notification setting changed while a poll was under way is no longer switched back by
  that poll, and so no longer turned on again in Rehlko's service by the next change.
- Renaming the generator and changing **Automatic firmware updates** at about the same time
  no longer undoes the first change: device changes go to Rehlko one at a time.
- `rehlko_energy_alert_cleared` carries the cleared alert's data, with the same `id` as the
  `rehlko_energy_alert` event that raised it (it was the ID as text, or an internal key).
- An unexpected error while reading a feed, the account or the maintenance notes is logged
  as an error with its details. It was noted only at debug level while that data stopped
  updating.
- A poll still under way when the integration reloads no longer announces its new entries a
  second time after the reload.
- Line breaks and other control characters in a generator's name become spaces, so a name
  can no longer forge lines in the log.

### Changed

- The **Notification** event entity no longer shows a notification's `tag` (your Rehlko
  account's user number) or its link, as every Home Assistant user can read entity states.
  The `rehlko_energy_notification` bus event, which only administrators can subscribe to,
  keeps both.
- `scripts/capture.py` refuses redirects, so the token and API key are never sent on to
  another host; it does not write a capture through a symlink, and it puts the device ID in
  URLs as one escaped path segment.

## [1.06] - 2026-11-16

### Fixed

- **Refresh** and a change to a notification setting read the account's profile and
  notification settings again even in the first 15 minutes after the computer running Home
  Assistant starts. Until then they waited for the next 15-minute read.
- A feed that keeps failing for one generator (its activity log, alerts or notifications) no
  longer makes every poll read every feed of every generator. A failed read is tried again at
  the next poll and then at the usual interval, and other generators keep their own schedule.
  A generator whose details cannot be read no longer has its maintenance notes and cell plan
  read at every poll either.
- Raising **Notifications to fetch per generator** no longer announces older notifications as
  new. Anything older than all a feed showed before is remembered, not announced; the same held
  for the activity log whenever the service's answer reached further back than before.
- Events, on the bus (`rehlko_energy_*`) and from the event entities, are fired after the
  entities have the poll's new states, so a listener that reads a state when an event arrives
  sees the state the event describes.
- Actions find their account in the way current Home Assistant expects. They read a device
  property that Home Assistant 2026.10 deprecates and 2027.10 removes.

### Changed

- The account's device is called **Rehlko account**. Its name carried the account's email
  address, and so did the names and IDs of the notification switches. New entity IDs and every
  name now leave it out. Entity IDs that already exist are kept, so automations keep working;
  rename them in Home Assistant's entity settings if you want the address out of them.
- **Latest maintenance note**, **Last notification** and **Dealer** start disabled on new
  installations: every Home Assistant user can read entity states, and these hold free text,
  the generator's serial number and the dealer's contact details. The panel, which is for
  administrators, still shows all of it. Existing installations keep them as they are.
- The panel's script is a quarter of its former download (46 kB compressed instead of
  188 kB). The product photos are separate files beside it, and a browser fetches only the
  one for your generator.
- With several panels open, each poll prepares the panel's data once for all of them, and the
  account's profile is read alongside the generators instead of after them.
- **Download diagnostics** includes all the state the integration works out (as the panel gets
  it), with the IP and MAC addresses redacted.
- `scripts/capture.py --redact` leaves out everything **Download diagnostics** does, and the
  account's ID; it missed email, names, city, postal code, users and notification text. A
  capture file is readable by you alone.
- The repository's checks pin ruff and the third-party actions, use GitHub's current Node 24
  actions, keep no Git credentials in jobs that do not push, and require 85% test coverage.

## [1.05] - 2026-11-14

### Fixed

- The panel script registers its element only when it is not registered already. A second
  copy of the script on one page, such as a cached one beside a new one after an update,
  failed to load with an error.

### Removed

- `docs/REVIEW.md`, a dated record of two early reviews. Its lists of limits no longer matched
  the integration; the changes it led to are in this file.

## [1.04] - 2026-11-14

### Added

- [Moving from Home Assistant's built-in Rehlko integration](docs/migrating_from_core.md): how
  the two differ, which entity IDs and state values change, and the order to switch in.

### Fixed

- The **MAC address** sensor and the panel's Diagnostics tab show the address as your network
  does. The service reports its six bytes in reverse order, and that is what was shown.
- A load that the controller reports below zero is read as that load. **Generator load** and
  **Generator load (of rated)** showed the negative number, the panel did too, and **Energy
  produced** counted nothing for such a generator. Home Assistant's built-in Rehlko
  integration makes both corrections; they were found while comparing the two.
- **Download diagnostics** no longer includes the account's Rehlko user number, which was
  inside the `tag` of every notification, or the app's client ID, which was the sign-in
  token's `aud` claim.

## [1.03] - 2026-11-13

### Changed

- The **IP address** sensor and the panel's "Device IP" row are now called **IP address seen
  by Rehlko**. The value is where Rehlko's servers saw the controller's connection come from,
  not the generator's address on your own network, which the service does not report; the
  old names suggested otherwise. Entity IDs of existing installations do not change.

### Fixed

- On a phone, a long label in the panel's two-column lists (French's Diagnostics tab, for
  one) no longer squeezes the value beside it into a column a few characters wide; the label
  wraps instead.

## [1.02] - 2026-11-13

### Changed

- The panel's accent colour is Rehlko's blue (`#336EE5`, the one its website's buttons use)
  instead of green: tabs, buttons, checkboxes and the lit path of the power flow, which is
  that one colour whichever source feeds the home. Status colours are unchanged and still come
  from the Home Assistant theme. A theme can set `--rehlko-accent-color` to use another.

## [1.01] - 2026-11-13

### Fixed

- The **IP address** diagnostic sensor and the panel's Diagnostics tab show the controller's
  address (`100.100.0.69`), not the socket the service reports (`[::ffff:100.100.0.69]:42636`):
  the port is dropped and an IPv4 address written the IPv6 way is shown as IPv4. The **Server
  IP address** sensor is cleaned the same way.
- The **Controller firmware** entity shows its icon instead of the integration's logo.

## [1.00] - 2026-11-13

### Added

- Translations for German, Spanish, French, Italian, Japanese, Dutch, Polish, Brazilian
  Portuguese and Simplified Chinese, covering the integration (setup, options, entities, states,
  actions, errors) and the sidebar panel. Catalogues live in `scripts/locales/`; the build
  script generates and validates every language.
- The panel follows each user's language, number format, clock, time zone and unit system
  (°C and kPa on metric installations), and names enum values with the integration's own
  translations. The sidebar title and calendar event titles use Home Assistant's language.
- Confirmation before starting an exercise or deleting the schedule; "Show more" for long
  activity and notification lists; a link from the panel to the generator's device page;
  keyboard navigation between tabs.
- Translated dropdowns for the exercise mode, frequency and controller in the action editor,
  and field help in the setup and options dialogs.
- Wi‑Fi, cellular and transfer-switch signal strength are enum sensors with translated states.
- Brand images: Rehlko's icon and logo, with white versions for dark themes, built from the
  files on Rehlko's Brand Portal. Home Assistant 2026.3 and later show them for the
  integration; 2026.2 shows its placeholder.
- An **Energy produced** sensor (kWh), estimated from the generator's load between polls and
  kept across restarts, for the Energy dashboard.
- Load-module and PIM settings can be switched, changed and renamed from the panel's Profile
  tab.
- Devices of generators that leave the account are removed once they have been missing from
  three consecutive account readings.

### Changed

- Setup asks only for your email and password. The Energy Mgmt. app's own client ID, client
  secret and API key are built into the integration and are no longer saved with the account.
  A form for entering them by hand appears only if Rehlko refuses them, and **Reconfigure**
  keeps a section for them. An entry that holds a copy of the same values drops it the next
  time it loads.
- Versions are numbered `MAJOR.NN` from 1.00 (1.01 … 1.99, then 2.00), and releases are
  published by the repository's Release workflow.
- Catch-all diagnostic entities are created disabled. They are still listed on the device
  page; enable the ones you want.
- Entity unique IDs include the account, so a generator shared with two configured accounts no
  longer collides. Existing entities are migrated and keep their IDs, names and history.
- The panel's subscription sends the activity log, notifications, maintenance notes and entity
  list only when they change. With a full activity log (300 events, 100 notifications) an
  update measured on sample data drops from about 145 kB to about 4 kB.
- Reconfigure no longer sends the stored client secret and API key to the browser; leave those
  fields empty to keep them.
- The panel's power flow is one row — utility, home, generator — with the active source's
  connection highlighted. Generator load is shown only while the generator runs.
- The panel uses Home Assistant's theme variables for cards and status colours, so custom and
  dark themes apply; warning and error banners keep readable text on any theme.
- The sidebar menu button shows only where Home Assistant hides its sidebar.

- Authentic manufacturer generator images, selected by model with labeled representative
  images for other models. Images ship in the panel bundle and preserve their aspect ratios.
- Model and light/dark theme selectors in the local preview.

### Fixed

- After the host restarts, the account details and notification settings are read on the first
  poll. They used to wait until the machine had been up for fifteen minutes, which left the
  notification switches missing after a reboot, and the activity feeds could be read twice.
- The firmware update's summary passes Home Assistant's validation: it reads "Released:
  2026-11-01. Scheduled installation: …" in every language.
- No deprecation warnings on Home Assistant 2026.10: devices are looked up, linked and removed
  in the way newer versions expect, and sign-in no longer uses a retired aiohttp helper.
- A password sign-in that Rehlko's sign-in service refuses (for example because the account
  requires multi-factor authentication) is reported as such, not as a wrong password.
- Diagnostics no longer include the account's ID. Log lines name the integration, not the
  account's email address. Credentials and tokens are excluded from object representations, so
  they cannot reach a log or traceback by accident.
- The panel no longer labels alerts "resettable at generator" from a flag that means the
  opposite and that the homeowner API cannot act on.
- Devices no longer create "Outside" and "Utility room" areas in every home; the account device
  is registered as a service.
- A generator whose details request keeps failing is logged once, and once more when it
  recovers, instead of on every poll.
- Announced feed items are saved when an account unloads, so a reload within the ten-second save
  delay cannot fire the same events twice.
- The panel reads the API's offset-less timestamps in the server's time zone, as the integration
  does, so times are right when the browser is in another zone.
- The panel's flow arrows had no size and never rendered; overview cards now use the full width.
- Blank generator and load names are rejected instead of being sent to the service.
- Initialize panel dependencies before registering its JavaScript route; recover subscriptions
  on reconnect and display connection failures. Add a working local sample preview.
- Restrict raw account WebSocket data and domain actions to administrators; validate controller
  ownership and prevent credentials from following HTTP redirects.
- Disable controller actions on failed telemetry, deduplicate long feeds correctly, preserve
  feed history across failures, serialize notification writes, and discover new generators
  across all platforms.
- Preserve failed note drafts, restore notification toggles after errors, add sidebar navigation
  and scrolling, avoid unrelated renders, and correct calendar recurrence drift.
- Replace the inaccurate SVG generator drawing and invented hardware/colour effects with
  unmodified product imagery; keep operating state in the status indicator.
- Update vulnerable development dependencies and add real Home Assistant lifecycle, HTTP,
  WebSocket, configuration-flow, DOM and production-bundle tests.

## [0.1.0] - 2026-11-12

Initial release.

### Added

- Cloud integration for Rehlko (formerly Kohler) home standby generators via the Energy Mgmt.
  app's `/kem/api/v3` API, with Okta (OAuth 2.0 password grant + refresh token) authentication.
- A device per generator, a sub-device per automatic transfer switch, and an account device for
  notification preferences.
- Full entity coverage — sensors, binary sensors, buttons, selects, numbers, datetime, switches,
  text, event entities, a calendar, and a firmware update entity — plus a catch-all that exposes
  any API field without a dedicated entity.
- Writes: start/stop exercise, create/edit/delete the exercise schedule, sync the controller
  clock, add maintenance notes, set and rename load-module / PIM parameters, rename the
  generator, toggle automatic firmware updates, and toggle account notification categories.
- Bus events and `event` entities for the activity log, alerts (raised/cleared), app
  notifications, and derived power events; adaptive polling (faster while running or during an
  outage).
- A **Generator** sidebar panel (Lit + Vite) with a state-aware generator rendering, live power
  flow, operating statistics, and tabs for overview, controls, activity, maintenance, profile
  and diagnostics.
- Services, including read-only ones that return the activity log, alerts, maintenance history,
  notifications, raw payloads and the controller parameter catalogue.
- Diagnostics with personal data redacted.
- Documentation of the API and authentication model, and the reverse-engineering method used to
  reconstruct them, under `docs/`.

[0.1.0]: https://github.com/kedube/ha-rehlko/releases/tag/0.1.0
