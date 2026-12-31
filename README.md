# PAANI · Prototype 2

PAANI estimates the next **reported water arrival** in one locality at a time. A 48-hour gap might mean a delay, a missing report, or both. The app cannot distinguish those cases from the timestamps alone.

[Open resident reports](https://radhadevangam-ops.github.io/Paani/) · [Try the simulation](https://radhadevangam-ops.github.io/Paani/?demo=1)

## Using the public pilot

* Choose English or Telugu (తెలుగు). Check that your water comes from the **Mandalapalli** supply area before reporting. To practise with test data, open **How it works → Try simulation**. Use **Resident view** to return.
* Choose the **Arrival date** and **Time (IST)** when water started flowing. Tap the date to choose a different month or year. The arrows move by a day. PAANI suggests the most recently submitted time for the selected area and IST date from the 250 reports in history. Tap one of up to three distinct reported times or enter your own. With no matching report, the time starts blank. **Use now** fills the current date and time. Leave duration blank if unknown or still running. Check your entry before confirming it.
* You can report an arrival even if you or another resident already submitted the same date and time. Each submission has its own ten-minute undo option. Matching times in one locality count as one arrival and do not generate another alert. If you made a mistake, undo that entry and submit the corrected time.
* If PAANI asks **Check AM or PM**, compare your time with the earlier report. Tap **Edit** to correct your entry or confirm the time you observed. PAANI never flips a time automatically. The check happens before saving or sending a water alert.
* For a past supply, use the real arrival time from your records. PAANI records the submission time separately. After you save an earlier arrival, its date stays selected for your next entry. **Added later** means the report was submitted on a later calendar day in India.
* The area, arrival and optional duration are public. The form does not request a name, phone number, street address or device location. Use **Undo report** in the same tab within ten minutes to exclude a mistake. A correction can be submitted afterwards. Excluded rows remain in storage for review.
* **Arrival history** shows the most recent 250 reports by arrival time. When several months are available, use the month menu to narrow the list. The forecast and the time gap between consecutive reports are independent of this filter. **Forecast checks** replays reported arrival times. **Saved forecasts** compares estimates issued in advance with later reports. The two sets of results answer different questions.
* If several people report the same supply, tap **Group by arrival** in **Arrival history** to see the time used for each supply, how many reports contributed, and the gap to the preceding supply. Tap again to see individual reports. PAANI assigns each grouped arrival to the month of its middle time in IST.
* A forecast marked **early** was before the reported arrival, so someone relying on it might wait. A **late** estimate could mean missing water. Errors under 30 seconds count as on time. Error averages still include those small differences. Scores compare against reports, which can be incomplete or incorrect.
* The tracker refreshes roughly every two minutes while visible and idle. When a time is available, the dashboard highlights it in yellow. After the estimate or its window passes, **Past estimate** keeps its original date and uses a lighter yellow. A time calculated from older reports can describe a past date even if those reports were submitted today. PAANI never inserts a supply for an empty date. Never rely on this tracker as an official supply schedule.

The simulation uses synthetic reports so that you can try a missed arrival without adding anything to the resident database. Use the resident form only for actual arrivals in the selected locality.

### Share and install

Open the [resident page](https://radhadevangam-ops.github.io/Paani/) and tap **Share QR code** at the bottom of the page to show or save the [QR code](https://radhadevangam-ops.github.io/Paani/frontend/PAANI-QR.png). It opens the public resident page without any simulation, preview or tracking parameters. If the public address changes, regenerate the QR image and update the resident link in the dashboard.

Tap **Add to Home Screen** to use the browser's install prompt or see instructions for Safari and Chrome. When opening a link from a messaging app, switch to the system browser first. The home screen icon opens the resident dashboard. Live reports need an internet connection. The service worker displays opted-in alerts. Reports, forecasts and personal data stay out of its cache. It never queues submissions.

The [public link](https://radhadevangam-ops.github.io/Paani/) opens the dashboard on GitHub Pages. It preserves simulation, preview, and locality parameters. The screen and time fields work while the Render API wakes up. The dashboard checks the connection for up to 90 seconds and enables submission once the locality and its reports load. Once the server confirms a report, PAANI updates the entry list and enables the form while the forecast and grouping refresh in the background. A refresh keeps your manual edits. If the server does not confirm a submission, check the history before retrying.

The [previous link](https://paani-yjo1.onrender.com/app/) still works. On supported devices it saves a copy of the layout for repeat openings, but the very first visit can still show Render’s startup screen. Replace old printed codes and home screen shortcuts with the public link to avoid that screen. Alerts belong to the site where they were enabled. To move them, turn them off on the old site and turn them on once on the new site.

The API allows credential-free browser requests from the published Pages origin only on the resident endpoints. Administration stays on Render. Keep the API version, versioned dashboard assets, and the service worker layout version in sync on releases.

### Water alerts

On the resident page, select **Water alerts → Turn on alerts → Allow**. On iPhone or iPad with iOS or iPadOS 16.4 or later, first add PAANI to the Home Screen in Safari and open the new icon. On Android use a supported browser such as Chrome. Choose **Send test alert** to check just this device without submitting a report. In the same menu you can change your alert area or language, or turn alerts off.

A resident needs to report a start in the last 15 minutes with the duration blank. A notification gives the reported start time in IST and the area. Check your own tap. Water can reach homes at different times. There is no automatic sensor. The first eligible report can trigger an alert without independent confirmation. Reports with a duration, old records, forecasts and simulations never trigger alerts. Undo cannot recall a delivered notification.

The server checks the committed report and its area again before sending. An atomic per-area limit allows one batch per hour to avoid repeated alerts. Devices subscribed after the report are skipped. Delivery is best effort. Each message expires at the push service 15 minutes after the reported start. A server restart, connectivity, device settings and browser restrictions can affect delivery. The test button uses the same delivery path and is limited to one test per subscription per minute.

**Deployment.** Apply the Web Push section of `schema.sql` and install `requirements.txt` before enabling alerts. Serve the dashboard over HTTPS. The server creates a stable VAPID signing key in the restricted `paani_push` schema on the first request for a public key. Keep the schema outside the Data API and keep it private in backups. The server stores a browser endpoint, subscription keys, area, language and subscription/test times. Only the public key is returned by the key route. Do not log subscription bodies or provider errors containing endpoint URLs. Turning alerts off removes the subscription. A 404 or 410 from the push service also removes it.

### Total page views

Each successful, visible opening of the resident page adds one view, including immediate reloads, new tabs and back or forward navigation. Opening the page three times in the same browser adds three views. The total cannot establish how many individual residents used PAANI.

The simulation, admin page, background updates, switching between open tabs, refreshing report data and language changes do not increment the counter. Use [the counter preview](https://radhadevangam-ops.github.io/Paani/?preview=1) to look at the live dashboard without adding a view. Report submissions from that page still affect the live database. Use the simulation to practice reporting.

Anyone can read the total and start time at [GET /visits](https://paani-yjo1.onrender.com/visits). The existing `total_visits` field holds the page view total. The page confirms each opening with its own single-use token so that duplicate network deliveries count only once. The counter uses no cookies and stores no individual viewing history, IP addresses or browser IDs. Browser privacy signals, blocked JavaScript, rate limits and network errors can reduce the count. Common automated clients are filtered, but this figure is an estimate.

Keep the pilot on one worker. Pending challenges live in process memory and expire after 60 seconds. Before running multiple workers, share the one-use challenge store between workers. Keep the `paani_metrics` schema outside the public Data API. Reapplying `schema.sql` preserves the original start and total. Old spreadsheets, archived reports and simulations are never used to populate the counter.

## Run the simulation

From the repository root with Python 3.11 or 3.12 in a fresh virtual environment, leave `DATABASE_URL` unset and run

```sh
python -m pip install -r requirements.txt
python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Open [the local replay](http://127.0.0.1:8000/app/?demo=1). No database or API key is needed. The site uses FastAPI. Opening an HTML file alone cannot run the Python calculation. Both `main:app` and `backend.main:app` refer to the same application.

1. Choose **Start with 3 arrivals**. Reset if needed. Two intervals of 24 hours give a 4 December estimate at 6 AM IST.
2. Tap **+48 h**, then **Add simulated report**. The next reported arrival is on 5 December. Open **See each prediction and outcome** to check the 24-hour miss.
3. Choose **One long gap**. Five checks have errors of 24, 0, 0, 0 and 0 hours. The average is 4.8 hours. The missing day stays in the error score. PAANI still estimates 6 AM without a zero-width range.
4. Choose **Variable gaps** to see a nonzero provisional interval. Choose **Growing gaps** for a counterexample. Each gap increases by 15 minutes. Always repeating the latest gap gets 15 minutes of mean absolute error versus about 34 minutes for PAANI across six checks.
5. Try [alternating mornings](https://radhadevangam-ops.github.io/Paani/?demo=1&scenario=alternating). Eight daily arrivals alternate between 6 AM and 11 AM. The next estimate is 6 AM IST. The checks still show early misses even after PAANI recognises the cycle. [Weekly pattern](https://radhadevangam-ops.github.io/Paani/?demo=1&scenario=weekly) uses the next weekday instead.
6. Try [6 AM, midnight, 11 AM](https://radhadevangam-ops.github.io/Paani/?demo=1&scenario=irregular). The two gaps are 18 and 35 hours. PAANI marks the timing uncertain. [Recent gaps matter](https://radhadevangam-ops.github.io/Paani/?demo=1&scenario=recent) shows when a weighted average wins. Open **Forecast checks** to see which rule was chosen.
7. Try [Four reports, one arrival](https://radhadevangam-ops.github.io/Paani/?demo=1&scenario=overlap). The four simulated starts are 12 minutes apart and each supply lasts three hours. All four reports stay visible. The forecast waits for another distinct arrival.
8. Try [Interrupted morning pattern](https://radhadevangam-ops.github.io/Paani/?demo=1&scenario=interrupted). A 6 AM and 11 AM alternation breaks twice. Open **Forecast checks** to see **Similar start times**. After the last 11 AM report, the estimate is 6 AM the next day. Earlier misses still make the range wide.
9. Try [Three homes per supply](https://radhadevangam-ops.github.io/Paani/?demo=1&scenario=homes). Nine simulated reports cover three mornings. The last three starts are 6:00, 6:10 and 6:40 AM. PAANI uses 6:10 AM for that morning. Both gaps are 24 hours, giving a next estimate of 6:10 AM on 4 December.
10. Try [AM to PM after two blank days](https://radhadevangam-ops.github.io/Paani/?demo=1&scenario=switch). Two mornings at 6 AM are followed by two dates without reports. The next three reports are 6:00, 6:10 and 6:20 PM on 5 December. PAANI estimates 6:10 PM on 6 December.
11. Try [Weekly pattern with missing days](https://radhadevangam-ops.github.io/Paani/?demo=1&scenario=weekgaps). Six days have no reports. After a Monday morning arrival, three earlier Tuesdays suggest 6 PM on Tuesday. The example uses simulated times.
12. Try [One and two days without reports](https://radhadevangam-ops.github.io/Paani/?demo=1&scenario=breaks). Reported arrivals are always at 6 AM. The estimate stays at 6 AM even when the history shows 48 and 72 hours between reports.

Try [Same time reported twice](https://radhadevangam-ops.github.io/Paani/?demo=1&scenario=repeat). Four reports cover three mornings at 6 AM. The two reports for 3 December both appear in history. **Group by arrival** shows one supply with two reports for that morning.

The **Original example** preset replays 12 and 14 December at 6 AM and 16 December at 8 AM. Removing two empty dates leaves timing gaps of 24 and 26 hours. Their 25-hour median gives 17 December at 9 AM. Two gaps do not give a historical check yet.

All examples use synthetic December 2026 times. The browser can keep the scenario in session storage. The replay endpoint recomputes results in memory with the same Python functions used in resident mode. It does not write to PostgreSQL. These numbers describe controlled examples only.

## How the forecast works

* [Report grouping](backend/forecast.py) sorts the starts and uses a fixed 45-minute window from the first start of each supply. A start at or after that first report’s known end begins a new supply. For starts over 45 minutes but less than an hour apart, both durations must be recorded and their overlap must cover at least 75% of the longer run. Additional starts cannot extend the window. These pilot thresholds can merge two nearby supplies or split reports of the same supply.
* Matching timestamps in a locality and source are counted in `report_count`. Each distinct timestamp contributes only once to the median and to evidence of an AM/PM change. The earliest active submission at each timestamp provides the duration used in grouping. Additional entries retain their own durations in history. Repeating a timestamp keeps the current forecast and the comparison round open.
* Each supply contributes one median timestamp to the forecast and replay. With an even number of starts PAANI uses the midpoint of the two central instants. It keeps seconds and handles midnight crossings before displaying the time in IST. One unusually late report has less influence on a group of three or more. Morning and evening supplies on the same date remain separate. The original reports stay in history.
* [Calendar and AM/PM handling](backend/schedule.py) counts full IST dates between grouped arrivals without a report. Each blank date removes 24 hours from the interval used to learn the clock time. Monday 6 AM to Wednesday 6 AM counts as 24 hours for timing. Monday 6 AM to Tuesday 6 PM is still 36 hours. Grouping, calendar weekdays, saved forecasts and reported errors use the real timestamps. The system cannot establish whether the supply stopped on an unreported date.
* When reports all fall in the same half of the day, the forecast stays in that half. A projection outside it falls back to the median clock time of up to three recent matching dates. Ranges that cross the supported period are withheld. A shift of six hours or more across periods is tentative until similar recent dates or reports agree. Established repeating schedules can still include both periods. Report counts measure observations, with no identity checks.
* A resident time 11 to 13 hours from a report on the same date or on at least two of the last three reported dates can trigger a check. A recent matching time can already support the new period. A 409 response with `detail.code` of `check_period` lets the resident review the time and explicitly resubmit with `confirmed_period` matching the entered AM or PM in IST. A second submission still undergoes all other validation.
* With two grouped arrivals, one gap gives an initial estimate. With four arrivals there are three gaps, enough to score the first forecast using the first two as history.
* The weekly check compares actual IST weekdays over eight weeks. It works back from each weekday’s most recent report, which must be within three weeks. Missing dates contribute no evidence. Multiple supplies on a date or a time that puts the spread above 90 minutes end that weekday’s run. At least two matching dates are needed for the target weekday.
* To identify a weekly schedule, at least four weekdays and at least two thirds of weekdays seen twice must have stable runs. At least one run needs three dates. Weekday medians must differ by at least two hours overall. A split on the latest day or a shift of at least three hours from its previous matching weekday blocks the weekly estimate. These thresholds are pilot assumptions.
* PAANI uses the median of the matching weekdays and shows the sample count. A weekly schedule with insufficient evidence for tomorrow can leave timing uncertain. The dashboard can show a separate conditional time for today after one or two full days without reports if the old estimate has expired and today’s weekday time is still ahead. This hint never replaces an issued forecast or changes a score. Neither estimate confirms supply.
* Otherwise PAANI looks for three repeats of a sequence of two to seven gaps, shortest first. Each position in the sequence must vary by at most 90 minutes, and the medians must span at least two hours. The median for the next position gives the forecast. A new report can break the pattern.
* Without a qualifying pattern, PAANI starts with the median. After five completed checks, it chooses a baseline with the smallest weighted mean absolute error among the median, mean, last gap and recent weighted average, in that tie order. Each step back multiplies a gap's weight by 0.65 in the recent average and an error's weight by 0.85 in the rule comparison.
* **Similar start times** looks at what followed earlier arrivals within 90 minutes of the latest clock time, including across midnight IST. It looks back up to 42 gaps and uses up to seven matches, one per preceding 24-hour offset. Each following arrival shifts forward by that many whole days. This preserves its time of day after removing blank dates.
* At least three matches must exist. At least half of the shifted times must be within 90 minutes of their median, which must be more than 15 minutes after the latest arrival. This alternative replaces the baseline only when it beat that round's chosen baseline on weighted average over at least five comparable checks in the last 21 rounds. Each older comparison gets 0.85 times the next comparison's weight. Strict weekday and cycle matches still take priority. None of the clock times are hardcoded into the predictor.
* Historical checks use only the arrivals and errors available before the event being scored. Rule selection and ranges use errors with blank days removed. The bars use the actual elapsed time, including those dates, and show the ordinary mean absolute error for each baseline and for PAANI's actual sequence of choices, including its early misses.
* A provisional range uses the nearest-rank 80th percentile of the last 5 to 12 absolute errors of PAANI's choices. For a weekday estimate, only prior weekday predictions with an arrival on the predicted date determine the time range. The full replay still scores misses across blank days. The lower end cannot precede the latest event. A zero radius or fewer than five checks suppresses the range. These thresholds are pilot assumptions. The window has no guaranteed coverage.
* The dashboard can show **Timing uncertain** for irregular early reports or a sudden large miss. When no pattern qualifies, a wide error range replaces a single time. A zero radius normally gives only a date. With regular recent gaps and the last five replay errors all below 30 minutes, the dashboard can still show a clock estimate with a caution (`steady`). The API retains a numerical estimate for evaluation, including on uncertain rounds. Check the `timing` field before displaying it.
* [If recent gaps repeat](https://radhadevangam-ops.github.io/Paani/?demo=1&scenario=uneven) illustrates what the shortest and longest of the last three to six gaps would mean after the latest arrival. It may appear for uncertain timing with at least three adjusted gaps if there is no unresolved period change and the example fits the supported period. It disappears after its end in resident mode. This example is separate from the forecast window and never enters prospective scoring. Water can arrive outside either range.
* PAANI groups up to 2,000 distinct start times per locality and source, then runs the forecast and replay on the latest 250 grouped arrivals. Individual history displays the latest 250 reports, including repeats. The display uses IST. Durations only affect grouping. Historical checks replay **arrival order**, so late submissions can change a replay. Use saved predictions for prospective evaluation.

## PAANI vs residents

Residents see PAANI’s forecast when they open the page. To take part in the optional comparison, select **Let me estimate first on future forecasts** in **PAANI vs residents**. The preference applies to this browser and locality. A forecast already seen on that browser stays visible. On the next eligible round, choose **Estimate first** to enter a future time in IST within 30 days, or **Show PAANI’s estimate** to skip. The report form remains available. The preview and simulation do not accept estimates.

The server accepts an estimate only while the saved forecast is pending and before its predicted time. Once an arrival is reported, it also excludes estimates submitted at or after the actual arrival. Revised, late and excluded forecasts do not count. The comparison uses only matched resident arrivals with eligible estimates. First it averages absolute resident errors within each arrival, then averages across arrivals. PAANI is scored on the same arrivals, each with equal weight. Lower mean absolute error is better.

The [comparison endpoint](backend/comparison.py) accepts `forecast_id`, a timezone-aware `predicted_at` and a random 32-character hexadecimal `receipt` at `POST /localities/{id}/estimates`. The browser remembers the current choice per locality. The private `paani_comparison` schema stores the forecast ID, a receipt digest, the estimate and server submission time. Keep it outside the public Data API. The resident overview returns the open forecast ID and aggregate scores.

Repeat submissions with the same receipt are rejected. Browser storage can be cleared and the forecast can be seen elsewhere. Participants choose whether to submit an estimate. These scores describe the submitted estimates and cannot establish unique participants or a general advantage over people.

## Resident setup

Use a separate staging database before connecting real data. Review [schema.sql](schema.sql) first. It creates missing tables, adds fields and an index, and enables row level security. It preserves existing reports. Use an owner to apply the SQL and a server-side role with the required access. Restrict the role to the tables and sequences it needs and configure appropriate policies if it is subject to row level security. Browser clients access FastAPI only.

1. Apply the SQL in the database editor. Store the PostgreSQL connection string as `DATABASE_URL` on the server. SSL is required by default. Use `PAANI_SSLMODE=disable` only on an isolated local PostgreSQL instance.
2. Set a strong private random `PAANI_ADMIN_KEY` on the server for administration. Missing keys disable management. Never commit keys or show them on camera.
3. Install the requirements. On a web service, start with `python -m uvicorn main:app --host 0.0.0.0 --port "$PORT"` from the repository root. Visit `/health` for configuration status and `/app/` to verify database access. The health route alone does not test connectivity.
4. Open `/app/admin.html` on localhost or HTTPS. Create or rename localities and review, exclude or restore incorrect resident reports. Use locality names only. Keep household details out of all fields. Verify both the empty view and a test report on staging.
5. On a configured server `/app/` defaults to resident mode. The test link `/app/?demo=1` remains isolated. Adding a resident report affects history. The resident API accepts timezone-aware arrivals from 1 January 2000 IST through the present. There is no rolling cutoff. An older report can affect the next estimate. Its submission time and any newly issued forecasts are always timestamped by the server. Duration is optional and must be a whole number of minutes from 1 to 1440 when entered. A completed supply cannot end in the future. Leave duration empty while water is flowing. The simulation still uses a duration.

The public pilot uses **Mandalapalli**. On a new installation set a general supply area name from the management page. Avoid exact addresses. A rename keeps the same locality ID and report history. The management link appears only when both the database and admin key are configured.

### Stored forecasts

[The database code](backend/store.py) serializes reports by locality. An arrival and its forecast update share one transaction. Repeat reports at the same instant stay in history and count once in the calculation. If the next estimate is already past, the service never backdates one. The ledger shows up to 25 recent entries. Its summary covers all eligible matches in this locality.

| State | Meaning |
| --- | --- |
| pending | A future estimate was saved. The next eligible reported event has yet to arrive. |
| matched | The next eligible report describes an arrival after issue. Error is the absolute difference in hours. |
| late | The arrival had already happened at issue. No score is awarded. |
| revised | An earlier entry or moderation changed the history. The original forecast stays in the ledger. |
| excluded | The reported outcome was excluded. Restoring a report does not retroactively grant a score. |

Another report of the latest supply can move the live estimate while the saved forecast and resident comparison stay fixed. The ledger references a real start from that supply in `based_on`, even when the median falls between reports. The first qualifying report **received** for a new supply closes a pending forecast. Later backfills do not retroactively change the matched timestamp. Reported arrivals have no independent verification. Review retention and moderation with the community before expanding the pilot.

### Public service limits and corrections

For an existing deployment, apply the updated idempotent schema before deploying the new server. It permits a missing duration, adds a private receipt digest and indexes recent forecasts. It preserves the existing reports. Keep database tables inaccessible to direct browser clients.

The resident API returns a one-time receipt with the successful creation response. The browser stores it in session storage. The server keeps a SHA-256 digest and checks the receipt against the report, area and server receipt time. POST a JSON body containing `locality_id` and `undo_token` to `/reports/{report_id}/undo` within ten minutes. Undo and admin exclusion share the same forecast update transaction. Do not log tokens or response bodies. Browser storage also holds the language preference and simulated scenario. Hosting providers may keep request logs.

The guard accepts JSON for writes. It limits bodies to 4 KiB or 64 KiB for simulation. Per-process quotas apply over a rolling minute.

| Requests | Per client address | Total |
| --- | ---: | ---: |
| Submit report | 30 | 120 |
| Submit estimate | 12 | 120 |
| Change alert settings | 20 | 180 |
| Send a test alert | 4 | 40 |
| Undo | 12 | 60 |
| Simulation | 60 | 240 |
| Administration | 24 | 90 |
| Public database reads | 120 | 600 |
| Page view count reads | 120 | 600 |
| Page view confirmations | 60 | 300 |

The app keeps client addresses in memory for rate limiting and sends a Retry-After header on HTTP 429. The guard uses the ASGI client address. Configure Uvicorn's FORWARDED_ALLOW_IPS only for trusted proxies. People sharing an address may share a quota. Limits reset on restart and apply independently to each worker. They slow bursts but cannot verify whether reported arrivals are genuine. Use deployment-level limits for a larger audience. The admin API stays disabled until PAANI_ADMIN_KEY is configured.

## Tests

```sh
python -m pip install -r requirements-test.txt
python -m unittest discover -s tests -v
```

The default suite uses no database. For the additional PostgreSQL tests, provision a disposable empty database named `paani_test` on `127.0.0.1` and set `PAANI_TEST_DSN` to its connection string. The tests install the schema and write simulated inputs there. Do not use a shared database. See [the hidden-outcome test](tests/test_forecast.py) and [integration tests](tests/test_postgres.py).

## Development note

Prototype 2 builds on the existing FastAPI, PostgreSQL and browser project. DM Sans is included under the [SIL Open Font License](frontend/dm-sans-OFL.txt). Simulation data is synthetic.

## Preserving Prototype 1 records

The private archive stores transcriptions of documented arrivals separately from the live tracker. It has no public upload or read route. It does not contribute to resident counts, predictions, the forecast ledger, or usage statistics. A historical observation can be evidence of an arrival. An estimate computed later from that observation is a retrospective calculation.

Keep the original files unchanged in two private locations. Work from copies, give each entry a unique short source ID, and keep the mapping to originals separately. Avoid personal identifiers. Only transcribe timestamps supported by the source. Use IST for both the reported arrival and the original recording time. If only the recording date is known, leave the recording time blank. Memory-only entries and simulations stay in the private workbook. The label Documented is a manual classification and requires checking against the original.

### Owner import

1. Apply [archive/setup.sql](archive/setup.sql) once in a transaction after the main schema. Keep this schema outside the Data API. No public site access is needed. The archive uses its own database clock for import timestamps.
2. Install the test requirements in a local environment for the Excel reader. Keep the workbook outside the repository. Use the Arrivals sheet with the column names in [the importer](archive/import_records.py), B6 through I6. Data begins in row 7. Enter a short ID such as LOG01-007 with letters, digits, dots, underscores or hyphens. Give each documented arrival a date and time. Leave the duration empty if unknown.
3. Run the offline check with `python -m archive.import_records /private/arrivals.xlsx --area "Pilot area"`. Review the source evidence, entry count, skipped rows and any duplicates. Incomplete documented arrivals stop the import. Retain partial entries in the master workbook and make a separate import copy containing reviewed rows.
4. To import, set PAANI_ARCHIVE_DSN privately for the authorized owner using TLS. Add `--locality-id <id> --commit` to the check command after confirming both the ID and area. For the original Mandalapalli workbook, keep the **Pilot area** alias. For sheets labelled Mandalapalli use `--area "Mandalapalli"`. The importer inserts a batch in one transaction. Duplicate source IDs or identical arrival timestamps for the same area trigger a rollback. Check existing records before retrying an interrupted import.
5. Compare the saved row count and range with the reviewed copy. Keep a separate private backup. A presentation can show redacted excerpts, the original arrival dates and the later import date. Only identify a record as an original app submission if the source establishes that.
