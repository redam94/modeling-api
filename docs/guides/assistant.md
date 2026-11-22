---
description: Use the assistant - a Gemini model that explains results, helps you choose a model, sets up an analysis and writes the words of a report - with your own API key, and know what it sends to Google.
---

# Use the assistant <span class="mapi-badge">v0.24</span>

The assistant is a helper in the web app. It uses a Gemini model from Google. It can do four
things for you:

| Task | What you get | Without the assistant |
|---|---|---|
| Explain | A result, a metric, a failed run or a validation problem in plain words, and a next step | The plain-language messages and the glossary |
| Choose a model | A ranked list of models for your data and your question, with reasons | **Help me choose** |
| Set up an analysis | A Guided template and its answers for a dataset, ready for you to check | The Guided steps |
| Write a report | The summary, a finding for each chart and recommendations | The words of the template |

Each task has a path that does not use the assistant. That path is always there. If you have
no key, if the assistant is off, or if the assistant cannot answer, the app shows that path.
Nothing in the app needs the assistant.

!!! note "What was tested with this release"
    An automatic check ran one turn of each of the four tasks against the Gemini API with a
    real key and the model `gemini-4-neon`. The automatic tests of the app use a local model
    that gives fixed answers.

## Quick path

1. Get a Gemini API key from Google. The key must be on a paid tier.
2. Open **Settings** and find **Your assistant key**. Enter the key and save it.
3. Open a model, a run or a dataset. Click **Assistant** in the header.
4. Select a task. Read the answer. If the assistant proposes an action, read the card and
   click **Start** only if you agree.

## Your key

You bring your own key. The platform does not pay for the model.

- **Who pays.** Each request goes to Google under your account. Google bills you.
- **Which key.** The assistant uses the model `gemini-4-neon`. Google gives this model only to
  paid-tier keys. A free-tier key does not work.
- **One key for each person and workspace.** Your key is yours. No other person can use it.
  An API token cannot use it.
- **How the platform keeps it.** The platform seals the key before it stores it. After you
  save the key, the app shows only its last four characters, its status and the time of the
  check. No screen and no API can show the key again.
- **The check.** When you save a key, the platform sends one very small request to Google
  with it. If Google refuses the key, the platform does not store it.

| Status | What it means | What to do |
|---|---|---|
| Accepted | Google accepted the key | Nothing |
| Not checked yet | The platform stored the key, but Google did not answer the check | Use the assistant. The first request checks the key |
| Does not work | Google refused the key, or the platform can no longer open it | Enter a key again |

To change the key, enter a new one. To remove it, click **Remove**. The platform also deletes
the key when you leave the workspace, and when the project, the workspace or your account is
deleted.

## What the assistant sends to Google

The assistant never sends a row of your data. A project admin selects how much of a project
the assistant can read, in **Settings**:

| Level | What can go to Google |
|---|---|
| Nothing about the data | Only your own words and public text of the catalog (the models and the templates) |
| Summaries | The names and the schema of datasets, metrics, check results, stored problems of runs, and chart captions |
| Details | The summaries, and also column profiles, the last lines of a run log, and the text of a spec |

On a platform for many workspaces, a project starts at **Nothing about the data**. On other
installations a project starts at **Summaries**. With **Nothing about the data**, the
assistant can still help you choose a model and explain a word.

The platform keeps no transcript of your conversation. It keeps counts only: turns, tool
calls and tokens for each person and day.

## Actions need your click

The assistant can propose an action: save a spec, start a fit, start an exploration, export
a report or start a workflow run. It cannot do the action.

A proposal shows as a card. The card shows the action, its target and its settings. These
come from the platform's own check of the proposal, not from the words of the model. The card
has two buttons, **Start** and **Not now**. **Start** runs the action one time, as you, with
your role. If your role does not permit the action, the app refuses it as usual.

## Limits

| Limit | Default | What happens |
|---|---|---|
| Tokens for each person in a day | 200,000 | The assistant stops for the day. Each task shows its usual path |
| Turns for each person in a minute | 10 | The app tells you when to try again |
| Tool calls in one turn | 12 | The platform tells the model to give its answer. If it does not, the task shows its usual path |
| Time for one turn | 150 seconds | The task shows its usual path. An answer usually takes 20 to 50 seconds |

An operator can change these limits. See
[Configuration](../operations/configuration.md).

## Reports

When you export a report, the dialog shows **The words of the report**. The template writes
these words from the results that the platform stores. You can change them. **Write it for a
business reader** asks the assistant to write them.

The platform checks the words of the assistant before it shows them. Each chart must be a
chart of the report. Each number must be a number that the platform stores for the model. If
one check fails, the platform uses the words of the template.

A report with words from the assistant says "Written with an AI model" on its summary page.
See [Export a report](model-explorer.md#export-a-report).

## Turn the assistant off

- **For one person:** remove your key.
- **For one project:** an admin sets the level to **Nothing about the data**.
- **For the platform:** an operator sets `MAPI_ASSISTANT_PROVIDER=off`, or uses the kill
  switch `assistant_enabled`. See [Administration](administration.md#kill-switches).

The dashboard chat is a different feature. It uses the platform's own key and its own
model. The assistant never uses that key, and the dashboard chat never uses yours.

## If something goes wrong

| What you see | Cause | What to do |
|---|---|---|
| "You have not added a Gemini API key" | You did not add a key | Add a key in **Settings**, or use the usual path of the task |
| "Your Gemini API key does not work any more" | Google refused the key | Check that the key is complete and on a paid tier. Enter it again |
| "The assistant is turned off for this workspace" | An operator turned it off | Use the usual path of the task |
| "This project sends nothing about its data to Google" | The level of the project is **Nothing about the data** | Ask a project admin to change the level |
| "You used all of your assistant allowance for today" | You reached the token limit of the day | Use the usual path of the task. The allowance starts again the next day |
| "The AI model did not answer in time" or "The AI model could not answer" | Google did not answer | Try again, or use the usual path of the task |
| "The answer of the AI model did not pass the app's checks" | The platform refused the answer, for example because of a number that it does not store | Try again, or use the usual path of the task |
