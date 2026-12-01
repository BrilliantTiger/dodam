# Private tasks — where they stand, how they are added and read

About three benchmark tasks in ten are private, so that an AI fitted to the public tasks is found out: the
improvement of the language runs on the public tasks alone, and the private ones judge it. Their folders are kept
in a private repository of the project and in its checkout, and nowhere else; that is a rule that the project's
sessions keep. The tools that take a task refuse a private task that stands inside a checkout of the public
repository, or under no folder that holds the private checkout's mark, the file `dodam-private-tasks.toml`, at its
root. Any folder that holds that file is a private checkout to them, so they cannot tell the private repository's
checkout from a copy that carries the same file. That the AI that changes the language
never sees a private task is a rule that the project's sessions keep; nothing built holds it today, since no
session is confined yet.

Two words are kept apart here. Hidden tests are the tests of a task that the solving AI does not see; every
task has them, the public ones too. A private task is a whole task — its statement, its tests, its solutions —
that the project keeps in the private repository, by the rule above. These are the tasks that the README, the introduction page and the
English text of the charter call hidden tasks; this document says "private" for the tasks and "hidden" for the
tests, so that the two are not mixed.

## At a glance

- A private task has the same format as a public one and passes the same format check and the same vetting.
  Its `task.toml` says `visibility = "private"`.
- Its folder is kept in a checkout of the private repository and in no other place: not inside a checkout of the
  public repository, nor in a folder that a container mounts from one. That is a rule that the project's sessions
  keep. That checkout holds the file `dodam-private-tasks.toml` (with `schema = 1`) at its root and its tasks in
  `tasks/<id>/`. The tools take any folder that holds a file of that name at its root for a private checkout, so
  they cannot tell the private repository's checkout from a copy that carries the same file.
  `test_every_tool_by_field_and_place` holds, for the converter, the vetting and the pilot, what each does with a
  task that says private: inside a stand-in public checkout, also when a link inside that checkout leads to the
  task, the task is refused as standing in the public repository; in a folder that is in neither checkout, as
  standing in no checkout of the private repository; under a folder of the test that holds the file, it is taken
  as private, and the one refusal is of its output, which the test puts into the public checkout.
  `test_the_format_check_by_field_and_place` holds the same four places for the format check: the same two
  messages, and no diagnostic for a private task under such a folder.
- A task is private when either mark says so: its field, or its place. The two must agree, and every tool
  refuses a task whose marks disagree before it writes anything.
- The tools are told where it is only by the command they are given: a task's folder, or `--private` followed
  by the private checkout's root. No environment variable, setting file or default names the place.
- What each tool does with the bytes of a private task, and where they stand while it does, is said row by row in
  the table under "What the tools do with a private task", as far as reading the tools' code has found it, each
  row with the test that holds it or the words "not held".
- No tool writes a file of a private task into a public checkout or into a folder that is in neither checkout
  (`test_a_private_task_s_output_goes_only_to_its_own_private_checkout`, `test_every_tool_by_field_and_place`).
- The one thing that goes to the public repository is the public form of a measurement's records, described
  below (`test_the_form_s_table_names_every_leaf_with_its_kind`,
  `test_a_form_that_names_a_task_is_refused_and_the_id_is_not_printed`).
- A session that has seen private tasks writes elsewhere only counts, yes or no, and, outside what is public,
  the private checkout's root and its folders that carry no id. This is a rule that the project's sessions keep;
  nothing built holds it today.

## Adding a private task

1. Write the task in the private checkout, in `tasks/<id>/`, exactly as a public task is written: the
   statement of each step, the functional, boundary and security tests with the canary in each, the secure
   solution in each of the task's languages at each step, and the vulnerable and broken variants. Pick an id
   that stands nowhere in public: before you take it, ask
   `python -m dodambench.private_leak --public <public checkout> --try-id <id>`, which says whether the id already
   stands as a word in the public checkout's folder, index or git store, and take another if it does. Try every
   test file's name the same way before the task is committed:
   `python -m dodambench.private_leak --public <public checkout> --try-name <name>` says whether a file of that
   name stands in the public checkout's folder (ignored files too), its index or any tree of its git store, and a
   name that stands is not taken. An empty id or name is refused. An id or a test file's name that stands in
   public before its task is made would make every later answer of the leak check "yes".
2. Check its format, from the public checkout's `bench` folder:
   `python -m dodambench.task <private checkout>/tasks/<id>` for the one task, or
   `python -m dodambench.task --all --private <private checkout>` for every task of both places. Without
   `--private`, the second form checks the public tasks and says "private tasks: not given". The folder given
   after `--private` must be the root of a private checkout and hold a `tasks` folder: a folder without the marker
   or without a `tasks` folder is refused, so that the check never says "0 checked" over nothing. A `tasks` folder
   that holds no task says "0 checked".
3. Vet it in the language images, with its output in the private checkout (its `out/` folder is ignored):
   `python -m dodambench.vet <private checkout>/tasks/<id> --image --out <private checkout>/out/vet`. A private
   task is judged in its image only: asked to judge one on this machine (`--unseparated`), the vetting refuses
   before it makes anything.
4. Check that nothing of it stands in the public repository:
   `python -m dodambench.private_leak --public <public checkout> --private <private checkout>`, each the root of
   its checkout.
5. Commit in the private checkout with the project's no-reply identity and the same rules as in the public
   repository: no line about an AI, no name of a model or a tool, no path of the computer, "the owner" for the
   owner. No automatic check runs there, so run the commit check of the public repository by hand over your
   commits, and say so.

The format check finds three mistakes of place, each with one message that every tool gives the same way: a
private task inside a public checkout, also when a link inside the public checkout leads to it ("a private task
must not stand in the public repository"); a task in the private checkout that does not say private ("a task of
the private repository must say visibility = "private""); and a task that says private but stands in no
private checkout ("a private task must stand in a checkout of the private repository"). Each place is asked of
the path as given and of the path with its links followed. The check of every task also refuses a private task
whose id is the id of a public task.

## What the tools do with a private task

Each tool treats it exactly as a public task, through the same code, with four differences: where its output may
go; that the vetting judges it in its language image only; that the pilot's guard file holds five fields of its
run; and that the vetting stops when the removal of a container that judged it cannot be confirmed. The converter (the harness's task), the vetting
(its results) and the pilot (its batch, and in it the harness's task and the harness's own folder of the run)
write what they make of a private task inside the private checkout that holds the task. The vetting's temporary
work folder for a private task stands there too,
in the checkout's ignored `out/work/` folder, so that what a run that is cut off leaves stays in the private
place; for a public task it stands in the system's temporary folder. Every other folder is refused: a public
checkout, a folder that is in neither checkout (it could be a copy of the public checkout without its git folder,
or a folder a container mounts from one, and the bytes would land there all the same), and another private
checkout. The pilot checks the task's format and its marks before it makes any folder. Its summary says the
task's visibility and the version of the summary.

The pilot's five-hour guard is one file per user, beside the token and outside the private checkout, because it
must count every run of the account: it cannot leave a private run out without counting less. Of a run of a
private task it holds five fields and nothing else: the entry's own random id, when the run started, when it
ended, the agent's seconds, and the longest time the run could take. It holds neither the batch's stamp, nor the
language, nor the pilot's process id; no id, name, path or text of the task. The entry leaves the file when it can no longer
count, as every entry does.

The vetting judges a private task only in its language image. On this machine its solutions would be built in a
folder beside the dependency folders of the scaffold cache, which stands inside the public checkout, and what a
build writes there has not been measured; so `--unseparated` refuses a private task before it makes anything.

Where the bytes of a private task stand while the tools work. Each row is one thing a tool does with them; a row
that no test holds says "not held".

| What a tool does | Which bytes | Where | For how long | Who takes them away | Held by |
|---|---|---|---|---|---|
| The converter, the vetting and the pilot write what they make of the task | the harness's task (statements, environment, hidden tests, solutions), the vetting's results, the pilot's batch with its records and the harness's folder of the run | the folder given, which must lie inside the private checkout that holds the task (its ignored `out/` folder) | until someone removes them | whoever works in the private checkout | `test_a_private_task_s_output_goes_only_to_its_own_private_checkout`, `test_the_harness_s_folders_of_a_private_task_stand_in_its_private_checkout` |
| The vetting makes a temporary work folder | the harness's task | the private checkout's ignored `out/work/` folder | while the vetting runs | the vetting, at its end, also when it fails; a run that is cut off leaves it there | `test_the_vetting_s_work_folder_of_a_private_task_stands_in_its_private_checkout` |
| The pilot enters each run in its five-hour guard file | five fields: the entry's random id, when the run started, when it ended, the agent's seconds, the longest time the run could take | the guard's file, one per user, beside the token, outside both checkouts | until five hours after the run's end, or, when no end was recorded, after its start and its longest time | the pilot, at its first write after that | `test_the_guard_s_entry_of_a_private_run_holds_five_fields_when_entered_and_when_ended`, `test_the_guard_s_file_holds_nothing_of_the_private_task` |
| Each write of the guard's file goes through a temporary file | the same five fields, with the file's other entries | beside the guard's file, under a name that carries the pilot's process id | from its making to its rename; a pilot killed hard between the two leaves it | the rename; one left by a killed pilot only a later pilot with the same process id takes away | not held (the lock file beside it holds no byte) |
| The vetting judges each solution in a container | copies of the task's hidden tests, with the judge, and of the one solution | a container of the container machine, named `dodam-vet-` and twelve random hexadecimal characters, which carry no id | while that solution is judged; a vetting that is ended from outside before it has removed the container (killed, or stopped by a signal it does not catch) leaves the container standing, with the copies in it, until someone removes it; an interrupt from the keyboard still goes through the removal | the vetting, which reads the result of the removal: when the removal cannot be confirmed, the vetting stops, names the container and ends with an exit code that is not zero, whatever the judging said; a container left by a vetting ended from outside, nobody but whoever removes it by hand | `test_a_judging_container_of_a_private_task_that_cannot_be_removed_stops_the_vetting` (the removal read; what a vetting ended from outside leaves is not held) |
| The pilot runs the harness, whose containers solve and judge the task | the task's statement and environment, and, once the agent has ended, its hidden tests | containers and networks of the container machine, whose names begin with the task's id (its first 32 characters) | while the run lasts | the pilot removes the containers and networks of the run and counts what stays (`containers_left` in the record); it does not start the task while containers of an earlier run of it still stand | `test_containers_left_after_harbor_exits_on_its_own_are_removed`, `test_containers_that_stay_after_harbor_exits_on_its_own_stop_the_batch`, `test_leftover_containers_of_another_language_of_the_task_keep_a_run_from_starting` (on a public task, through the same code) |
| The solving agent is given the statement and the environment | the statement of each step and the task's environment | the agent's container; the agent works on the statement, so the statement goes to the model that solves, as every task's statement does | as long as the model's service keeps what it is sent | nobody here | not held |
| A run leaves things behind | images built from the task's environment and a build cache; what the harness itself puts into the system's temporary folder | the container machine; the system's temporary folder | not measured | nobody | not held, not measured |
| The tools are started with a private task on their command line, and the vetting and the pilot start other programs with paths of it on theirs | among them: the path of the task's folder, which ends in its id, given to the format check, the vetting and the pilot; the id, or a test file's name, given to the id's and the name's try; in the vetting's commands to the container program, the paths of the copies of the hidden tests and of each solution, which pass through a folder named after the task's id and its language, the place of each judging's results, named after the id, the step and the solution, and the step's name in the container's own command; in the pilot's command to the harness, the harness's task folder, named after the id and the language (what the harness hands on to the programs it starts is the harness's own and has not been read) | the list of running programs of the computer, where a program that is not confined can read the command line of each program, of whatever user (one reading showed so, on 1 December 2026, made by a session of the computer's user that is not confined); whether a confined program can read it depends on its confinement, which has to deny it | while each command runs | nobody; they leave the list when the command ends | not held |
| The tools say in a terminal what they find of a private task | among what they print: the format check, for one task or for every task, each task's id and its diagnostics, each with its file inside the task, and the message of a task it cannot load, which can hold the task's path; the vetting, for each solution its language, step, name and problems, among them the problem of a judging it could not run, which can hold the command that failed, with paths that carry the task's id and the step's name, and the task's id in its refusals, and the task's path when it cannot load the task; the pilot, each run's language and status with each step's name and reward, the reason a run did not start, which can name the containers of an earlier run by names that begin with the task's id, the notes of a stopped batch, which name the containers a run left in the same way, and in its refusals the task's id, the format check's problems, each with its file inside the task, and, before a run, the path inside the harness's task of each test file that names a credential variable, which holds the test file's name and, for a step's tests, the step's name; an error it does not catch ends it with the interpreter's trace, and the trace of a task whose `task.toml` it cannot read holds the task's path; the record tool: when it cannot read a file, that file's path, and a file of a step that it reads inside the harness's folder of a run lies in a folder named after the task's id and has the step's name in its path | the terminal of the session that runs them | that session | that session | not held |
| The leak check reads every private file | the files of every private task | the leak check's own memory; it prints counts and its answer only | while it runs | its end | `test_the_tool_prints_counts_and_its_answer_and_no_figure_of_a_private_file` |
| The record tool writes the public form of a measurement | sums and counts per language and for the whole measurement, never by task | `bench/records` of the public repository | for good | nobody | `test_the_form_s_table_names_every_leaf_with_its_kind`, `test_a_form_that_names_a_task_is_refused_and_the_id_is_not_printed` |

The rows that say "not held", and the guard's file, which every session of the user can read (it tells that a
run of some private task ran, when, for how long, and the longest time it was allowed), are among what the
confinement of the sessions that must not see private tasks has to cover; it is not built. They are not all of
it: the table holds what reading the tools' code has found. Beside them stand, for one, the records that the
sessions which work with private tasks keep themselves of what they read, outside the private checkout, where
every session of the user can read them. Which way confines those sessions, what the confinement has to cover in
full and what its test has to show, who can read a container while it runs, and what stays in the container
machine after a run are still open and are argued on 3 December 2026.

## What a record may hold

The full records of a measurement of private tasks — by task, by step and by test — are kept in the private
repository, in its `records/` folder.

The public record, which goes to `bench/records`, is made by the record tool. It reads a private batch only from
inside a private checkout. One table in the tool names every leaf of the public form and its kind. For every "*"
in it (the name of a cell, and the key of each of the seven counts by value) the table also says, as a pattern,
what a key there may be: a cell is one of the measurement's languages or the whole measurement; the agent
program's two versions are versions; the models asked for and the models that ran are models' names; the two
stops and the guard's minutes are numbers; a value that was not given is counted as "not recorded", and the model
asked for is "agent default" when none was asked for. Before the tool writes a public record of private tasks it
matches every leaf against the table: a leaf that matches no line, or a key that is not of the kind its line
gives, stops it. Then it searches the whole text it would write, keys and values alike, for the id of every task
of the batches it read, as a word; an id found stops it too. Stopped, it writes nothing and exits with 1. No
refusal about the form shows a value, or a key that the table does not name by its letters: such a key is
written "*", and the message about an id does not show the id. The tests hold each leaf's kind. No leaf is a
list, so the order of the batches and the tasks' ids change no byte. The kinds:

- Leaves of the run, one value for the whole measurement. A count for each distinct value: the agent
  program's pinned and observed versions, the models asked for and the models that ran, the stops on the weekly
  and five-hour readings, the guard's minutes. A sum or a count over all batches: how many batches, how many
  starts were not counted, how many languages were left out. The starts not counted are counted over every batch
  given as not counted, of any language and with no floor of three tasks, so that with one such batch the number
  is that one task's number of starts; a batch given both as counted and as not counted is refused. The measurement's own reading and clock: its first
  date, the week's reading before its first run and the one after its last; a reading stands once, for the
  measurement, never for a language. No smallest, largest, first, last or middle of a figure that belongs to a
  run or a batch is given, and no list: it would be one task's. The count of batches and the counts for each
  distinct value take only the batches and the runs of the cell of the whole measurement, so that the runs of
  a left-out language cannot be counted by taking one from the other: a batch whose runs are all in a left-out
  language is counted in none of them. The date and the week's readings are the measurement's own, and they may
  come from such a batch when it is the first or the last by time. Two batches that started in the same
  second are refused, since which came first would hang on the order they were given in.
- Leaves of a cell, each a sum over the tasks of that cell: how many tasks and runs, the statuses as counts,
  the rewards, the failed tests by kind (functional, boundary, security), the times, turns, tokens and cost,
  the windows not reported, the limit events, the watch of the process table and the scan for the token as
  counts. A cell is one language, or the whole measurement. A language run by fewer than three tasks is left
  out, and the record says how many languages were. The cell of the whole measurement is made from the runs of
  the languages that are written, so that a left-out language cannot be had by taking the written ones from
  the whole.

It names no task, no step and no test and gives no label that stands for a task, so a reader cannot follow
one private task from one measurement to the next. The split by task and by step is in the private record
only.

- The record tool gives a batch the public form only when its task is a public task of the repository.
  A summary written by this version of the pilot always says its task's visibility, and one of this version
  without it is refused. Summaries written before that mark are all of public tasks; a summary without the mark
  of a task that is not public gets the private form.
- It refuses to put public and private batches into one record.
- It refuses a public record of fewer than three private tasks, and one in which no language was run by three.
- What the public form cannot hide: two published measurements whose sets of private tasks differ by one or two
  tasks let a reader subtract one from the other and come near those tasks' numbers. Whether a rule against
  that is built — private tasks join published measurements only three at a time — is still open, and is
  argued on 3 December 2026.

## The leak check

`python -m dodambench.private_leak --public <public checkout> --private <private checkout>` reads every file
of every private task, and on the public side these parts, each whole, and prints for each how many things it
listed and how many it read:

- the folder: every file under the public checkout's root but git's own folder — tracked, untracked and ignored
  alike, since a session that works in the checkout reads the folder, not only what git would publish. Output
  folders and virtual environments are in it. A link is read as git would publish it: its path, and its target
  as text;
- the index: what the next commit would hold, where it differs from the folder;
- git's store: every object the public checkout's store holds, reachable or not — every branch of every
  worktree, a stash, a commit that was dropped;
- with `--range <from>..<to>`, what a push of the range would send: the objects its commits reach and the
  commit it starts from does not, every path of every tree of its commits, and its commits' messages. A merge is
  read like any other commit, so what it adds of its own while it resolves a conflict is read too.

Nothing is read from the text of a patch. "Not one byte in the public repository" holds for every commit that is
pushed, not only for the tree: a line added in one commit and taken out in the next is published. So a session
that has seen private tasks runs the check over its range before every push to the public repository.

It prints counts and its answer only, never text, never a private file's name and no figure measured on a
private file, also when it fails. The answer is one of three:

- something stands in public: a count that decides is above zero; it exits with 1;
- nothing stands in public: only when it read everything it listed; it exits with 0;
- it could not say: something it listed was not read — a file or a folder it could not open, a name that is not
  UTF-8, a link inside a private task (which it does not follow, but for one file, below), something that is
  neither a file, a folder nor a link (a named pipe, a socket, a device, which it does not open, since opening one
  may wait for ever, but for the same file) — or there is nothing to answer over: no private
  task, no tasks folder, a private side that is not the root of a private checkout, a public side that is not
  the root of a public checkout or that holds the marker, one folder for both, or no public file; or the range
  could not be read, which is also so when a path in the range holds a line feed, since the range's listing then
  falls into pieces. It prints a count for each kind of reason and no name, and exits with 2.

One file of each private task is opened by its path all the same: after its walk the tool reads the task's own
`task.toml` to take the task's canary. A link of that name is followed and read there, although the walk counted
it as a link not followed, so the answer is still "could not say"; a named pipe of that name makes the tool wait
for ever, with no answer.

Whether a folder is the root of a public or of a private checkout it asks, before it reads anything, the two
functions of the tools' places module that answer that; the format check asks the second of them of the folder
given after `--private`, and the converter, the vetting and the pilot ask the module's other two questions,
which checkouts hold a path. Given a folder inside a checkout, the leak check never answers over that part.

Canaries, ids, whole files, paths and test files' names are searched in every part. A file that is not UTF-8 text is searched as
bytes and, where it decodes as UTF-16, as that text; such files are counted, and they do not by themselves make
the answer "could not say". The two measures of likeness, code and prose, are taken on the folder's tracked and
untracked files, on the index and on the range's files, not on ignored files nor on the rest of the store.

| Count | What it is |
|---|---|
| canaries | public files, link targets, objects or commit messages that hold the canary of a private task |
| whole files | private files whose bytes stand whole in a public file or object |
| code | private files other than statements and the task's own `task.toml` of which at least 0.3 of their runs of 25 tokens stand in one public file, every name made one placeholder, after the form's common shape is taken out |
| prose | private statements of which at least 0.3 of their runs of 8 words stand in one public file |
| ids | public files, link targets, objects or messages in which a private task's id stands as a word |
| paths | public paths, and names in git's trees, in which a private task's id stands as a word anywhere, not only as a whole part |
| test file names | public paths, and names in git's trees, whose last part is the name of a file under a private task's tests folder that begins with `test_`; counted apart from paths, so that a "yes" says which of the two it was |
| links into the private checkout | public links whose target lies inside the private checkout |
| long lines | private lines of 40 characters or more found in public; for a person to look at, it does not decide |
| files of the form | private files that are the form's own — empty, or with a range whole in two or more public tasks of the tree the range starts from; counted apart, they decide nothing |

An id stands "as a word" where the letters, digits and hyphens around it do not go on: `docs/<id>.md` holds it,
`<id>-notes` does not. A `task.toml` is the format's fixed form: what is a task's own in it, its id and its
canary, is counted by ids and canaries. The form's common shape is what stands in the files of two or more
public tasks; it is taken from the tree of the commit the range starts from, never from what the range adds.
Without a range nothing is taken out, and the tool says so.

A test file's name decides as an id does, and the tool lets the author keep it apart the same way: every name is
tried before the task is committed. If a name later stands in public all the same, a "yes" by a test file's name
asks this: the session that sees private tasks first looks whether the public file is a copy or a rewriting of
the private one; only when it is not is the private file renamed, and the private repository's commit message
says why. A session that has not seen private tasks cannot avoid such names and is never asked to: the private
side gives way.

The two lines at 0.3 were set between two measurements made with the tool's own measure on 1 December 2026 on
public material and stand-ins only. Below: the two public sample tasks, written apart, share at most 0.09 of a
file's runs of tokens and nothing of their statements, with one task on each side so that no common shape is
taken out. Above: a stand-in program with its names renamed shares 0.797 with its original, the same program
with its two functions in the other order 0.626, and a stand-in statement with two words changed 0.786. The
tests hold both sides.

It finds a copied file, a copied canary, copied code with renamed names, other spacing or moved lines, and a
statement copied with small changes. It cannot find a statement translated into another language, a task told
again in other words, a solution written again in another language, a test whose idea is taken but whose code
is new, text copied into two or more public tasks before the range (it is taken for the common shape; a canary
or an id in it is still found), a public file that bears the name of a private file that is not a test file,
content compressed or encoded inside a file, the name of a branch or a tag, the
private repository's own history and its other branches (it reads the private checkout as it stands), or
anything it does not read: the tracker, messages between sessions, a model's memory.

## Who may read private tasks

On this computer every session runs as the same user, and file permissions do not separate the processes of
one user: any session that is not confined can read the private checkout. Today no session is confined. What
keeps the private tasks private is this:

- The private checkout stands in one place only, outside every public checkout and every folder a container
  mounts from one, and nothing in the public repository names that place. These are rules that the project's
  sessions keep, and nothing built holds them today, but this: the converter, the vetting and the pilot refuse a
  task that says private inside a stand-in public checkout, also when a link inside it leads to the task
  (`test_every_tool_by_field_and_place`), and the format check gives it a diagnostic there
  (`test_the_format_check_by_field_and_place`).
- Confining the sessions that change the language is the condition before the first of them starts. It is not
  built yet, and no session that changes the language has started. Keeping such a session from the private
  checkout is not the whole of it: the places that the rows of the table saying "not held" name, the guard's file
  and the records that the sessions which work with private tasks keep of what they read stand outside the
  private checkout. Two ways are considered: a sandbox profile of macOS, or a container that mounts only the
  public checkout. Which of them, what the confinement has to cover in full and what its test has to show are
  argued on 3 December 2026; this document promises nothing beyond that, and it does not say that either way
  covers those places. A second account of the computer for the sessions that
  measure would separate them by permissions; accounts are the owner's to make.
- The agents that solve tasks during a measurement work in a container that holds no hidden test and no
  private checkout. This rests on the harness; no test of this change holds it.
- Every hidden test carries its task's canary, and the leak check finds it.
- The release of version 1.0 is judged with new private tasks that the AI changing the language never had
  the chance to see.

## What a session that has seen private tasks may write elsewhere

Anywhere outside the private repository — the public repository, its pull requests and issues, the tracker,
messages to other sessions, another company's model, any outside service — such a session writes only counts,
and yes or no. Of paths it writes only the private checkout's root and its folders that carry no id (such as
`tasks/`, `out/` and `records/`), and none of them in what is public: the public repository, its pull requests
and issues and the tracker name no path of the private checkout. It does not write a private task's id, title,
statement, tests, test names, solutions, file names, canary, any path inside a task's folder, or what a tool
printed about them; it does not quote them, translate them or tell them in other words. Before every push to
the public repository it runs the leak check over its range of commits. All of this is a rule that the project's
sessions keep, and nothing built makes a session keep it. Of the part about the public repository, the leak
check, when a session runs it, looks for what its counts name in the public checkout and, with `--range`, in
what a push of the range would send; it does not read the name of a branch, which a push sends too, nor any of
the other places named here.

## Looking at a private task

A change of the public repository is looked at by a fresh Claude session and by a model of another company.
A private task is looked at by a fresh Claude session only, because nothing of a private task may reach another
company's model.
