# PAANI · Prototype 2

PAANI estimates the next **reported water arrival** in one locality at a time. A 48-hour gap might mean a delay, a missing report, or both. The app cannot distinguish those cases from the timestamps alone.

[Try the simulation](https://paani-yjo1.onrender.com/app/?demo=1) · [Open resident reports](https://paani-yjo1.onrender.com/app/)

The simulation uses synthetic reports so that you can try a missed arrival without adding anything to the resident database. Use the resident form only for actual arrivals in the selected locality.

## Run the simulation

From the repository root with Python 3.11 or 3.12 in a fresh virtual environment, leave `DATABASE_URL` unset and run

```sh
python -m pip install -r requirements.txt
python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

Open [the local replay](http://127.0.0.1:8000/app/?demo=1). No database or API key is needed. The site uses FastAPI. Opening an HTML file alone cannot run the Python calculation. Both `main:app` and `backend.main:app` refer to the same application.

1. Choose **Start with 3 arrivals**. Reset if needed. Two intervals of 24 hours give a 4 December estimate at 6 AM IST.
2. Tap **+48 h**, then **Add simulated report**. The next reported arrival is on 5 December. Open **See each prediction and outcome** to check the 24-hour miss.
3. Choose **One long gap**. Five checks have errors of 24, 0, 0, 0 and 0 hours. The average is 4.8 hours. The fourth smallest error is zero, so the app withholds a misleading zero-width range and shows the worst miss.
4. Choose **Variable gaps** to see a nonzero provisional interval. Choose **Growing gaps** for a counterexample. Always repeating the latest gap gets 2 hours of mean absolute error versus 4.5 for PAANI across six checks.

The **Original example** preset replays 12 and 14 December at 6 AM and 16 December at 8 AM. The 49-hour median gives 18 December at 9 AM. Two gaps do not give a historical check yet.

All examples use synthetic December 2026 times. The browser can keep the scenario in session storage. The replay endpoint recomputes results in memory with the same Python functions used in resident mode. It does not write to PostgreSQL. These numbers describe controlled examples only.

## How the forecast works

* [Report grouping](backend/forecast.py) anchors a group at the earliest arrival and combines reports within 15 minutes of it. The dashboard still shows the raw reports. This threshold is a provisional design choice. It may merge separate arrivals or split reports of the same event.
* With two grouped arrivals, one gap gives an initial estimate. With four arrivals there are three gaps, enough to score the first forecast using the first two as history.
* In each historical check only earlier gaps and their errors are available to the selection rule. It tries the median, arithmetic mean and most recent gap. PAANI starts with the median for five checks. It then uses the smallest accumulated absolute error in the current locality. The rules have equal sample counts. Ties use the listed order.
* The PAANI score includes the initial five checks and every subsequent choice. It is not the score of whichever rule looks best after seeing all the outcomes. Five is a starting assumption and may adapt too slowly to a change in supply.
* A provisional range uses the nearest-rank 80th percentile of the absolute errors of PAANI's past choices. Fewer than five checks or a zero radius suppress it. The lower end cannot precede the latest event. There is no calibrated probability of coverage.
* Calculations use at most 250 recent raw reports from a single locality and source. The display uses IST. Durations are descriptive. Historical checks replay **arrival order**, so late submissions can change a replay. Use saved predictions for prospective evaluation.

## Resident setup

Use a separate staging database before connecting real data. Review [schema.sql](schema.sql) first. It creates missing tables, adds fields and an index, and enables row level security. It preserves existing reports. Use an owner to apply the SQL and a server-side role with the required access. Restrict the role to the tables and sequences it needs and configure appropriate policies if it is subject to row level security. Browser clients access FastAPI only.

1. Apply the SQL in the database editor. Store the PostgreSQL connection string as `DATABASE_URL` on the server. SSL is required by default. Use `PAANI_SSLMODE=disable` only on an isolated local PostgreSQL instance.
2. Set a strong private random `PAANI_ADMIN_KEY` on the server for administration. Missing keys disable management. Never commit keys or show them on camera.
3. Install the requirements. On a web service, start with `python -m uvicorn main:app --host 0.0.0.0 --port "$PORT"` from the repository root. Visit `/health` for configuration status and `/app/` to verify database access. The health route alone does not test connectivity.
4. Open `/app/admin.html` on localhost or HTTPS. Create or rename localities and review, exclude or restore incorrect resident reports. Use locality names only. Keep household details out of all fields. Verify both the empty view and a test report on staging.
5. On a configured server `/app/` defaults to resident mode. The test link `/app/?demo=1` remains isolated. Adding a resident report affects history. The resident API accepts only timezone-aware arrivals in the past or present with durations of 1–1440 minutes.

The tracker displays the original placeholder locality `string` as **Pilot area**. Set a clear public locality name in the management page before inviting residents to contribute. A rename keeps the same locality ID and report history. The management link appears only when both the database and admin key are configured.

### Stored forecasts

[The database code](backend/store.py) serializes reports by locality. An arrival and its forecast update share one transaction. Identical arrival instants are rejected. If the next estimate is already past, the service never backdates one. The ledger shows up to 25 recent entries.

| State | Meaning |
| --- | --- |
| pending | A future estimate was saved. The next eligible reported event has yet to arrive. |
| matched | The next eligible report describes an arrival after issue. Error is the absolute difference in hours. |
| late | The arrival had already happened at issue. No score is awarded. |
| revised | An earlier entry or moderation changed the history. The original forecast stays in the ledger. |
| excluded | The reported outcome was excluded. Restoring a report does not retroactively grant a score. |

The first qualifying report **received** closes a pending forecast. Later backfills do not retroactively change the matched timestamp. The ledger tracks submitted reports, not verified water distribution. Reports are anonymous and unverified. Add abuse controls and review local data retention, consent and access before wider use.

## Tests

```sh
python -m pip install -r requirements-test.txt
python -m unittest discover -s tests -v
```

The default suite uses no database. For the additional PostgreSQL tests, provision a disposable empty database named `paani_test` on `127.0.0.1` and set `PAANI_TEST_DSN` to its connection string. The tests install the schema and write simulated inputs there. Do not use a shared database. See [the hidden-outcome test](tests/test_forecast.py) and [integration tests](tests/test_postgres.py).

## Development note

This copy fixes a resident form issue. The simulation reset button now has its own identifier so the browser can clear the resident form and confirm a successful save.

Prototype 2 builds on the existing FastAPI, PostgreSQL and browser project. OpenAI Codex assisted with the implementation, replay, dashboard, tests and documentation in this revision. The example data is synthetic.
