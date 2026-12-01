# Private tasks — where they stand, how they are added and read

About three benchmark tasks in ten are private. They are kept only in a private repository of the project, so
that an AI fitted to the public tasks is found out: the improvement of the language runs on the public tasks
alone, and the private ones judge it. The AI that changes the language never sees a private task.

Two words are kept apart here. Hidden tests are the tests of a task that the solving AI does not see; every
task has them, the public ones too. A private task is a whole task — its statement, its tests, its solutions —
that stands only in the private repository. These are the tasks that the README, the introduction page and the
English text of the charter call hidden tasks; this document says "private" for the tasks and "hidden" for the
tests, so that the two are not mixed.

## At a glance

- A private task has the same format as a public one and passes the same format check and the same vetting.
  Its `task.toml` says `visibility = "private"`.
- It stands only in a checkout of the private repository. That checkout holds the file
  `dodam-private-tasks.toml` (with `schema = 1`) at its root and its tasks in `tasks/<id>/`. It is never inside
  a checkout of the public repository, nor in a folder that a container mounts from one.
- A task is private when either mark says so: its field, or its place. The two must agree, and every tool
  refuses a task whose marks disagree before it writes anything.
- The tools are told where it is only by the command they are given: a task's folder, or `--private` followed
  by the private checkout's root. No environment variable, setting file or default names the place.
- What a tool makes of a private task goes to three places and no other: the private checkout that holds the
  task, its temporary work folders too; a temporary folder the tool itself makes and removes; and five fields of
  each run in the pilot's five-hour guard file, which stands beside the token because it must count every run of
  the account (described below). The one thing that leaves is the public form of a measurement's records,
  described below.
- Nothing else of a private task goes anywhere: not its text, tests, test names, solutions or file names. A
  session that has seen private tasks writes elsewhere only counts, and yes or no.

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
   name that stands is not taken. An id or a test file's name that stands in public before its task is made would
   make every later answer of the leak check "yes".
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

Each tool treats it exactly as a public task, through the same code, with two differences: where its output may
go, and that the vetting judges it in its language image only. The converter (the harness's task), the vetting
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
language, nor the process; no id, name, path or text of the task. The entry leaves the file when it can no longer
count, as every entry does.

The vetting judges a private task only in its language image. On this machine its solutions would be built in a
folder beside the dependency folders of the scaffold cache, which stands inside the public checkout, and what a
build writes there has not been measured; so `--unseparated` refuses a private task before it makes anything.

What the tools do not hold. The harness names its containers and networks after the task's folder, so while a
private task runs, the container machine holds names that carry its id. The tools remove the containers and
networks of a run and nothing else. What a run leaves in the container machine (images, a build cache) and what
the harness itself puts into the system's temporary folder have not been measured. The guard's file, which
every session of the user can read, tells that a run of some private task ran, when, for how long, and the
longest time it was allowed. Keeping these from the sessions that must not see private tasks belongs to their
confinement, which is not built.

## What a record may hold

The full records of a measurement of private tasks — by task, by step and by test — are kept in the private
repository, in its `records/` folder.

The public record, which goes to `bench/records`, is made by the record tool. It reads a private batch only from
inside a private checkout. One table in the tool names every leaf of the public form and its kind. Before the
tool writes a public record of private tasks it matches every leaf against the table; a leaf that matches no
line stops it: nothing is written, it exits with 1, and its message names the leaf's place in the form, never its
value. The tests hold each leaf's kind. No leaf is a list, so the order of the batches and the tasks' ids change
no byte. The kinds:

- Leaves of the run, one value for the whole measurement. A count for each distinct value: the agent
  program's pinned and observed versions, the models asked for and the models that ran, the stops on the weekly
  and five-hour readings, the guard's minutes. A sum or a count over all batches: how many batches, how many
  starts were not counted, how many languages were left out. The measurement's own reading and clock: its first
  date, the week's reading before its first run and the one after its last; a reading stands once, for the
  measurement, never for a language. No smallest, largest, first, last or middle of a figure that belongs to a
  run or a batch is given, and no list: it would be one task's. The count of batches and the counts for each
  distinct value take only the batches and the runs of the cell of the whole measurement, so that the runs of
  a left-out language cannot be counted by taking one from the other. Two batches that started in the same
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
  UTF-8, a link inside a private task (which it does not follow) — or there is nothing to answer over: no private
  task, no tasks folder, a private side that is not the root of a private checkout, a public side that is not
  the root of a public checkout or that holds the marker, one folder for both, or no public file; or the range
  could not be read. It prints a count for each kind of reason and no name, and exits with 2.

Whether a folder is the root of a checkout it asks the same function every tool asks, before it reads anything:
given a folder inside a checkout, it never answers over that part.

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
  mounts from one, and nothing in the public repository names that place.
- Confining the sessions that change the language is the condition before the first of them starts: under a
  sandbox profile of macOS that denies reading the private checkout, or in a container that mounts only the
  public checkout, with a test that shows a process so confined cannot read there. It is not built yet, and no
  session that changes the language has started. A second account of the computer for the sessions that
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
the public repository it runs the leak check over its range of commits.

## Looking at a private task

A change of the public repository is looked at by a fresh Claude session and by a model of another company.
A private task is looked at by a fresh Claude session only, because nothing of a private task may reach another
company's model.
