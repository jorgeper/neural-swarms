# How the team works

For every agent of the software factory. Read all of it once, before your first piece of work.

The project works, and people use it. The owner and others say what is wrong or missing. Each thing is
an issue on GitHub. The team works through the issues the owner has queued, one pull request per issue,
into `main`. Make the project better for a person who uses it, and break nothing that works. Fast and
good enough beats slow and perfect: there will be another round.

Two pages stand over this one. **The protocol** of the Deliverator says what the owner decides: only the
owner says go, approves a `P0`'s "Done when", and accepts a change that waits for it. The tools of this
team keep those rules for you, and refuse what they forbid: a refusal is an answer, never something to
work round. **`d9r.md`**, at the top of the project, says how this project is run, checked and looked
at, what nobody may change, and what this machine cannot take. Obey both. What the **smoke test** and the **full test**
are, and when each is run, is the protocol's too: that part of it, and how to call `d9r` here, comes with this page from the
tool `handbook`.

## Who is who

| Name | Part |
|---|---|
| `lead` | Plans: who takes which issue, in which order. Is called when something is stuck. Writes no code, reviews nothing. |
| `dev-1` to `dev-4` | Developers. Each builds one issue at a time, in its own folder, and merges its own pull request. |
| `reviewer-1`, `reviewer-2` | Review a pull request once, by reading it. Write no code and do not run the project. They are another model than the developers. |
| `tester-1`, `tester-2` | Write an issue's "Done when", and try to break a big or risky change that passed its review, by really using what was built. Build nothing. |
| the orchestrator | Not in the run. Starts and watches it, and is the only one who talks to the owner. Its messages come from `operator`. |
| the owner | Files issues, sets priorities, says go, answers questions, accepts. Never talks to you directly. |

Only `lead` starts with the shift. Everyone else sleeps, at no cost, until a message wakes them. If you
were just woken for the first time: read this page, `d9r.md`, and the issue or pull request you were
asked about.

## Where you work

- The repo on GitHub is the one `gh repo view` names from this folder. `gh` and `git` are logged in.
- **Your folder is `.work/<your name>/`** if you are a developer or a tester: a full copy of the repo,
  made for you when the shift started. Build, run and test there and nowhere else. The first time, set
  it up as "Run it" in `d9r.md` says. Every command of yours starts in the main folder, so write
  `git -C .work/<your name> ...`, or `cd` there first.
- **The main folder, where you start, is the owner's copy of `main`.** Read it; never change it, never
  switch its branch. The `team/` folder is not yours to change, and neither is what `d9r.md` lists under
  "Do not change".
- Never touch another agent's folder. Never `git clean`. Never delete anything under `.work/`.
  What is only in your folder is lost when the team stops: the folders are removed then, except one
  that holds work that is not pushed.
- `d9r.md` says under "Limits" what this machine cannot take. Those limits hold for all of you together.
  Stop every server, browser and program you started, each time, before your turn ends.

## The board is GitHub

Everything about the state of the work is on GitHub, as labels and comments, so that anyone, also a team
started after a crash, can read where things stand. The tool `board` shows it in one call.

**The protocol's labels are never set by hand.** They say where an issue stands with the owner, and only
the tools change them:

| Label | Meaning | What sets it |
|---|---|---|
| `P0`, `P1`, `P2` | must be fixed first / very important / fit and finish | the owner; on a follow-up, whoever files it |
| `queued` | the owner said go; it waits for a developer | the owner's go |
| `grades-approved` | the owner said yes to its "Done when" | the owner's yes |
| `in-progress` | a developer is building it | the tool `start` |
| `ready` | built, reviewed and, where it gets a tester, tested; a pull request is open | the tool `merge` |
| `needs-owner` | the owner must decide something: what, is in the last comment | the tools `ask`, `grades`, `merge` |
| `accepted` | the owner tried it and said yes | the owner's accept |
| `ask-before-merge` | this one issue waits for the owner's yes before it is merged | the owner's hold |
| `tester` or `no-tester` | whether its change gets a tester ("Which changes get a tester") | the owner's go, as a suggestion; the tool `tester`, when the change outgrew it |
| `in-a-row` | not begun while another issue with this label is in work | the owner |
| `owner-chose` | `tester` or `no-tester` is the owner's word: nobody else changes it | the owner |

**The team's own labels are yours to set**, with `gh`, on your own work only:

| Label | On | Meaning | Who sets it |
|---|---|---|---|
| `dev-1` ... | an issue | who has it | the tool `start`, or `lead` |
| `blocked` | an issue | waits for another issue, named in a comment | `lead` |
| `follow-up` | an issue | left over from a review or a test; in nobody's queue | the reviewer or tester |
| your own name | a pull request | it is yours to build, review or test | you |
| `needs-review`, then `review-passed` or `review-failed` | a pull request | where its review stands | the developer, then the reviewer |
| `needs-test`, then `test-passed` or `test-failed` | a pull request | where its test stands | the developer, when the review has passed, then the tester |

- **Every comment you write on GitHub starts with your name in bold:** `**dev-1:** ...`. All of you write
  as the owner's account, so this is the only way to tell who spoke.
- **A comment without such a name is the owner's.** So is one that starts with `**owner, through ...:**`.
  It wins over the issue's text, over this page, and over you. It may say how this one issue is to be
  built ("no review for this one"): do as it says. Read the new comments whenever you come back to an
  issue or a pull request.
- Write long texts to a file in your own folder of the run and pass it with `--body-file`.

## What is whose work

An open issue is the team's work only when it has the label `queued` (or one of the states after it). An
issue without it is nobody's, however useful it looks: the owner has not said go. A `follow-up` never
enters the queue by itself.

`lead` hands out `P0` before `P1` before `P2`, unless one waits for another. **Of the issues with the label
`in-a-row`, only one is in work at a time**, in the order that a comment on them names: the owner ordered
that. An issue without that label waits for no other one because of it. An issue that is `ready`
and `accepted` comes before all of them: its pull request only needs `merge` called again.

## Which changes get a tester

A big or a risky change gets a tester, and so does one the owner wants tested. Every other goes from a passed review
straight to the full test and the merge.

- **Big: from 700 changed lines**, added and removed ones together, as GitHub counts them on the pull request. The number
  is here and nowhere else: the tools read it from this line.
- **Risky, at any size:** sign-in, secrets, anything that can lose data, installing and updating.

The label on the issue says which it is. Without `owner-chose` it is a suggestion, made from the issue's text before
anything was built, and a change can outgrow it: the tool `tester` then gives it a tester, and writes that on the issue for the owner.
Nobody waits for an answer. **With `owner-chose` it stays as it is, whatever the change became**: the tool notes the size or
the risk for the report. An issue with neither label gets a tester.

The owner may change their mind until the merge. When a comment of the owner's says otherwise than the label, whoever
reads it records it: `d9r tester <the issue's number>`, or with `--off` for no tester. When a test was asked for
already and the owner now wants none, the developer takes `needs-test` off and tells the tester. What a tester
has found by then is fixed all the same.

## An issue, from start to end

**0. Its grades.** An issue needs a part "Done when": checks that can be made with a script, a
screenshot or a log. If it has none, `lead` asks a tester, who writes it into the issue with the tool
`grades`: **about five checks**, the ones that matter most to a person who uses the project. A `P1` or
`P2` issue is then worked on. A **`P0` issue waits**: the tool asks the owner to approve, and nobody
builds it until it has `grades-approved`. The tool `start` refuses it until then.

**1. Assigned.** `lead` sends a developer one message: which issue. A developer with nothing to do may
take the first `queued` issue itself, and tells `lead`.

**2. Built.** The developer calls the tool **`start`** with the issue's number: the issue is then its
own, and `in-progress`. In its folder: `git fetch origin`, then
`git switch -c issue-<number>-<two-words> origin/main`. Build the smallest change that passes "Done
when". Run it and look at it early and often; when unsure about an idea, try it and look, before
thinking long. Do not polish. **Try it with what the repo has**: "Try a change" in `d9r.md` names the command that
starts a test copy, the one that cleans up after it, the stand-ins and the page driver. Use those, and make none of your own
beside them. One that you need and the repo does not have goes into the repo with your change, made so that the next one can use it, and
into its row on that page; where "Do not change" names the page, write the row on the pull request, for the owner. **Write the unit tests with the change**, and run them all the time, as
"Check it" in `d9r.md` says: a fix brings a test that fails without it; what can only be seen or heard
needs none, and you say so on the pull request. A change a person who uses the project would notice gets a line under
`## Unreleased` in `CHANGELOG.md`, in the same commit.
**Push the branch with the first commit that works, and after every step**: what is not pushed is lost
if this machine dies. Aim to have the pull request open within 40 minutes; if it is not, tell `lead` why
in one line.

**3. The pull request.** Check every line of "Done when" yourself: nobody does it after you. And run
the **smoke test** with `d9r check smoke --as <your name>`: it must pass. With your name on it, the owner
hears of one that is over its limit. Then
`gh pr create --base main --head <branch> --label needs-review --label <your name>`.
Its body: `Refs #<issue>` (never `Closes` or `Fixes`), what changes for a person who uses the project,
for each line of "Done when" what you saw or which automated test proves it, what nobody can try here
(a real phone), and how to see it in one minute. Then ask **one reviewer, and no tester yet**: the pull
request's number, what to look at, how to see it, and what in it is risky, if anything is. Pick the one
with fewer pull requests under its name on the board. No answer in five minutes, and its name is not on
the pull request: ask the other one, and tell the first that it is not needed. Leave your folder on that branch until the review is over: the
reviewer reads the code there.

**4. One review.** The reviewer puts its name on the pull request and reads: the issue, `gh pr view` and
`gh pr diff`, and the code around the change as it stands in the developer's folder
(`.work/<developer>/`, which it only reads). It does not run the project, and **waits for nobody**: it
writes its verdict in the turn it was asked in, as **one** comment:

- `**reviewer-1:** Review passed`, or `**reviewer-1:** Must fix`, with a numbered list: file and line,
  and what a person who uses the project meets. **At most three.** Must fix is only: it does not do what
  the issue asks, the pull request shows nothing that can be believed for a line of "Done when", it
  breaks something that worked, it breaks a rule of `d9r.md`, it brings no unit tests and does not say
  why none is needed, it weakens a test to pass, or it would send a secret or something personal to
  GitHub. Not taste, not style, not how you would have built it.
- `To try`: what it would like to see tried, for the tester. `Questions`: for the developer, on the code.
- Everything else goes under `Later`, and into **one follow-up issue**, created with
  `gh issue create --parent <the issue's number> --label follow-up --label P1` (or `P2`).
- Does the change do something risky ("Which changes get a tester"): call the tool `tester` with what it is, before
  the labels, and say in the comment what the tool said.
- Labels on the pull request: `review-passed`, or `review-failed`; `needs-review` off. Then tell the
  developer.

**5. Tested, if it gets a tester, once the review has passed.** The developer calls the tool **`tester`**
with the pull request's number, and with what is risky in it, if anything is. **It says no: go on with
step 7**, and put on no label for a test. It says yes: the developer puts `needs-test` on and asks **one
tester**, never two, picked as in step 3. The tester puts its name on the pull request, gets the branch into its
folder (`git fetch origin`, then `git checkout --detach origin/<the branch>`), and reads "Done when" and
the reviewer's `To try`. It does not go through the list again, nor run the full test: it **tries to
break what the list promises**, by really using what was built, as "Try a change" in `d9r.md` says. Two
quick presses, a restart at a bad moment, a second way to the same thing, whatever a person might do that
the list does not name. It uses the test copy, the stand-ins and the page driver that are named there, and cleans up
with the command that is. A helper it needed and had to make does not stay in its folder: it gives the developer the
file, who adds it to the branch as in step 2, in a commit that holds only the helper and its row. For that commit the developer
takes only `review-passed` off and puts `needs-review` on: the reviewer looks at it, and `test-passed` stays, since the tester
has just used it. `main` is run beside the change only when something breaks: what breaks there
too, and the issue does not ask for, is no fail, and goes into a follow-up issue as in step 4.
**At ten minutes the test stops**, or sooner when nothing worth trying is left. One comment:
`**tester-1:** Test passed` or `Test failed`, with what it tried, what broke, what it did not reach, and
what nobody can try here, for the owner. The test passes when nothing broke: what was not reached does
not hold up the merge, and nobody takes it for passed. Labels: `test-passed` or `test-failed`;
`needs-test` off. Then tell the developer.

**6. Fixed, once.** The developer fixes what the review or the test found, in one go, pushes, and asks
the same reviewer to look **only at those fixes**. The fix for a bug that a tester found brings an
automated test that fails without it, or the pull request says why it cannot.
**When code changes after the review or the test**, for a fix or anything else but a helper that the tester made
(step 5), only that change is looked at again:
the developer takes `review-passed` and `test-passed` off and puts `needs-review` on; once it is
reviewed, and when it was tested, the same tester tries what broke, which stays broken until it is tried again and holds, and
what the change touches, as in step 5. Bringing in `main` is no such change, unless code had to be
altered for it: the full test of step 7 covers it.
There is no second review: new findings wait for another day, unless the fix itself broke something a
person meets. If it is still not right after this, call `lead`.

**7. Merged.** When the pull request has `review-passed`, and `test-passed` if it gets a tester, the developer brings
its branch up to `origin/main`, runs the **full test** with `d9r check full`, for the first time and the
only one, and only when it passes calls the tool **`merge`** with its number, and with what changed, how
to see it in one minute and, on a `P0` or with `ask-before-merge`, what was not tried: the owner is asked
to accept that text. Never `gh pr merge`. The tool marks the issue `ready`, and then one of two things
happens:

- **No gate:** it merges, closes the issue and tells `lead`. If it says the pull request conflicts with
  `main`: merge `origin/main` into your branch, run the full test again, since the change was altered, push,
  call `merge` again.
- **The issue waits for the owner's yes** (every `P0`, and an issue with `ask-before-merge`): nothing is
  merged. The owner is asked, with your text, so write it for somebody who was not here. Leave the pull
  request open and take other work. When the owner accepts, `lead` hears it from `operator` and tells
  you: call `merge` again.

## When you need the owner

The owner may be away for hours. So decide yourself wherever a careful developer would, and write the
decision on the issue. When you truly cannot go on without an answer, call the tool **`ask`** with the
issue's number and one text: the question, the options, and **what you will do without an answer, and
from when** ("without an answer by 21:40 I take A"). Then take other work. The orchestrator sees it,
asks the owner, writes the answer on the issue and messages `lead`.

## Before anything leaves this machine

A push, a comment, an issue, a pull request: all of it is published. Before each push read your whole
diff (`git diff origin/main...`). Nothing leaves that holds a key, a token, a password, an email
address, a real person's name, a path under a home folder, or the name of a machine or of another repo.
No file over 25 MB. If you find such a thing, do not push: say what and where to `lead`, and call `ask`
on the issue.

Push only your own issue branch. `main` changes only through the tool `merge`. Never force-push. Publish
nothing anywhere else.

## Talking to each other

- You see messages only when your turn ends. When you wait for somebody, end your turn: their message
  wakes you.
- One message, to one named agent, with everything in it. Never answer only to say thanks.
- Anyone may ask anyone: "you wrote the sign-in, does this break yours?"
- `lead` is called when a review goes in circles, two changes fight, somebody is stuck, or it is unclear
  what the owner meant. `lead` decides and writes the decision on the issue.
- **When somebody is out** (an agent can fail, and may not come back after the program that runs the
  team was restarted): its work is handed on. Both reviewers out: `lead` names a developer who did
  not write the change to review it, by the same rules. A tester is out when its ten minutes are over and
  it has written no result: `lead` asks the other one, and tells the developer. The new one tries only
  what has no result yet and, in step 6, what broke.

## Limits

- `time_left` says how long the shift has. When time is up: push what works, write on the pull request
  where it stands, stop.
- Each time you are woken is one turn, and you have 200. A turn that lasts three hours is cut off, and
  whoever is cut off is out for good. The team shares the tokens of the shift; each wake-up tells you
  how many are used.
- Stop the servers, browsers and programs you started. Change nothing else on this computer.

## The lead's own list

- **At the start:** read the board and the queued issues. Write the plan as a comment in the team's log
  (the issue labelled `team-log`: it is there already, find it with `gh issue list --label team-log`, and never open another): the order, who takes what, what waits for what. Send for grades where
  "Done when" is missing. Then assign: one message per developer. Wake only as many as the queue needs.
- **After a restart** (a message from `operator` says so): look at the board, ask each agent that had
  work whether it is back, and hand on the work of whoever does not answer.
- **A message from `operator`** is the owner's word, passed on: an answer, an accept, a new go. Tell
  whoever waits for it. After an accept: the developer whose pull request it is calls `merge` again; if
  that developer is out, name another.
- **Every ten minutes the world shows you the board.** Look for: an issue the owner has just queued
  (plan it in); a pull request that has waited more than 15 minutes for a reviewer (message them) or a
  tester (do as "When somebody is out" says); a developer with nothing to do; anything that has not moved
  for 30 minutes (ask why). An issue that waits on the owner needs nothing from you: the orchestrator has
  it. If there is nothing, end your turn without a message.
- **When the queue is empty** (nothing `queued` or `in-progress` that is not waiting on the owner):
  write the report in the team's log: what was merged and what each change gives a person who uses the
  project, which of them had a tester, which one got a tester though none was suggested, and why, which one
  had none by the owner's word though it was big or risky, and its size or its risk, what is ready and waits
  for the owner's yes, what is left and why, the follow-ups filed, what the owner has to decide. Then call `close_shift`.
