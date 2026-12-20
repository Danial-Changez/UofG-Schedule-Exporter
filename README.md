# UofG Schedule Exporter

![Extension icon](extension/icons/logo.png)

Turns your University of Guelph WebAdvisor schedule into calendar events: an `.ics` file, Google Calendar or Outlook. Two tools read the same schedule data from WebAdvisor's **PrintSchedule** page and build the same events:

| Tool                           | Folder       | How it reads the schedule                               |
| ------------------------------ | ------------ | ------------------------------------------------------- |
| Chrome extension (Manifest V3) | `extension/` | From the WebAdvisor tab you have open                   |
| Desktop app (Python, Selenium) | `app/`       | Opens WebAdvisor in Chrome and waits for you to sign in |

## How the dates are worked out

- Weekly classes run from the first to the last day of classes in the University's Schedule of Dates. They skip breaks and holidays and follow make-up days, such as Monday classes on a Friday.
- Those dates live in one file, [`extension/src/academic-dates.json`](extension/src/academic-dates.json). Both tools read it.
- A term missing from that file gets estimated dates: classes end 14 days before the term's last day, with Thanksgiving Monday and Tuesday and the Family Day week off. Both tools mark these terms "break dates estimated".
- Exams and other one-day meetings become single events.
- Sections you are registered in are exported. In a term with none registered yet, the planned sections are exported instead, as a preview.
- Meetings without a set time, such as online or TBD ones, are skipped.
- A meeting listed once per room becomes one event that names every room.
- Times are in `America/Toronto`.

### Add a new term's dates

Copy the term from the [Schedule of Dates](https://calendar.uoguelph.ca/) into `academic-dates.json`, using the term code as the key:

```json
"W27": {
  "classesStart": "2027-01-11",
  "classesEnd": "2027-04-12",
  "noClasses": ["2027-02-15", "2027-03-26"],
  "makeUpDays": { "2027-04-12": "FR" }
}
```

`makeUpDays` maps a date to the weekday whose classes run that day.

## Calendars

|                         | Google Calendar                                   | Outlook                                            |
| ----------------------- | ------------------------------------------------- | -------------------------------------------------- |
| Calendar                | "UofG Schedule", created on the first export      | "UofG Schedule", created once and found by name    |
| Access asked for        | `calendar.app.created`: only calendars it creates | `Calendars.ReadWrite`                              |
| Exporting again         | Updates events in place, removes dropped courses  | Replaces the exported terms' events                |
| Accounts                | Accounts on the OAuth app's test-user list        | Personal, work or school Microsoft accounts        |
| Breaks and make-up days | `EXDATE` and `RDATE` on the series                | Deleted occurrences, make-up days as single events |

Exporting changes only the app's own calendar, and other terms in it stay untouched. A work or school Microsoft account fails if the organization blocks users from approving apps.

## Chrome extension

### Install

1. Open `chrome://extensions` and turn on **Developer mode**.
2. Click **Load unpacked** and select the `extension/` folder.

### Use

1. Sign in to WebAdvisor and open your schedule's print page: `https://colleague-ss.uoguelph.ca/Student/Planning/DegreePlans/PrintSchedule?termId=W27`, with any term code.
2. Click the extension icon. Terms not yet over are ticked. Past terms are under **Earlier terms**. On any other tab the popup offers **Open my schedule**.
3. Press **Add to Google Calendar**, **Add to Outlook** or **Save .ics file**.

The result stays in the popup when you close and reopen it.

### Develop

CI uses Node.js 24.

```sh
cd extension
npm ci
npm test              # Mocha specs
npm run lint          # ESLint
npm run format:check  # Prettier
```

- `manifest.json` has a `key`, so the extension ID is always `lfjpfnbkeonllkipjpkffbaolchkbjbk`. The Google OAuth client and the Azure redirect URI are registered for that ID.
- `src/theme.css` holds the color tokens, derived from Guelph red `#c20430` with dark and high-contrast sets.

## Desktop app

A window that opens Chrome on WebAdvisor, waits up to 10 minutes for you to sign in, then lists your terms the same way the extension does. It follows your system's light or dark setting.

### Install and run

Requires Python 3.10 or newer with Tk, Google Chrome and a full clone of this repository: the app reads `academic-dates.json` and `theme.css` from `extension/src/`.

```sh
cd app
python -m venv .venv
source .venv/bin/activate
pip install -e .
python -m uofg_schedule_exporter.app
```

1. Press **Open my schedule** and sign in to WebAdvisor in the Chrome window. Chrome closes once your schedule is read.
2. Terms not yet over are ticked. Past terms are under **Earlier terms**.
3. Press **Add to Google Calendar**, **Add to Outlook** or **Save .ics file**. Google and Outlook sign-ins open in your browser.

Google needs an OAuth client of type **Desktop app** from the Google Cloud project, saved as `app/res/credentials.json`.

### Files in `app/res/`

The folder is gitignored. The app uses it wherever you start the app from.

| File                      | Holds                                    |
| ------------------------- | ---------------------------------------- |
| `Schedule.ics`            | The last export                          |
| `credentials.json`        | Your Google OAuth client                 |
| `token.json`              | The Google sign-in, readable only by you |
| `google_calendar_id.txt`  | The Google calendar the app created      |
| `outlook_calendar_id.txt` | The Outlook calendar the app created     |

Microsoft sign-ins are kept in memory only, so each Outlook export signs in again.

### Develop

```sh
cd app
pip install -e ".[dev]"
pytest
ruff check .
ruff format --check .
```

The tests use the extension's fixture, `extension/tests/fixtures/schedule.json`. One test runs the extension's model in Node and checks that both tools build identical events. It is skipped when Node is not installed.
