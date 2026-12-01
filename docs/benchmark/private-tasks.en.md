# Private tasks — where they stand, how they are added and read

About three benchmark tasks in ten are private. They are kept only in a private repository of the project, so
that an AI fitted to the public tasks is found out: the improvement of the language runs on the public tasks
alone, and the private ones judge it. The AI that changes the language never sees a private task.

Two words are kept apart here. Hidden tests are the tests of a task that the solving AI does not see; every
task has them, the public ones too. A private task is a whole task — its statement, its tests, its solutions —
that stands only in the private repository.

## At a glance

- A private task has the same format as a public one and passes the same format check and the same vetting.
  Its `task.toml` says `visibility = "private"`.
- It stands only in a checkout of the private repository. That checkout holds the file
  `dodam-private-tasks.toml` (with `schema = 1`) at its root and its tasks in `tasks/<id>/`. It is never inside
  a checkout of the public repository, nor in a folder that a container mounts from one.
- The tools are told where it is only by the command they are given: a task's folder, or `--private` followed
  by the private checkout's root. No environment variable, setting file or default names the place.
- Nothing of a private task goes anywhere else: not its text, tests, test names, solutions or file names.
  A session that has seen private tasks writes elsewhere only paths, counts and yes or no.

## Adding a private task

1. Write the task in the private checkout, in `tasks/<id>/`, exactly as a public task is written: the
   statement of each step, the functional, boundary and security tests with the canary in each, the secure
   solution in each of the task's languages at each step, and the vulnerable and broken variants. Pick an id
   and names for the test files that no public task uses.
2. Check its format, from the public checkout's `bench` folder:
   `python -m dodambench.task <private checkout>/tasks/<id>` for the one task, or
   `python -m dodambench.task --all --private <private checkout>` for every task of both places. Without
   `--private`, the second form checks the public tasks and says "private tasks: not given".
3. Vet it in the language images, with its output in the private checkout (its `out/` folder is ignored):
   `python -m dodambench.vet <private checkout>/tasks/<id> --image --out <private checkout>/out/vet`.
4. Check that nothing of it stands in the public repository:
   `python -m dodambench.private_leak --public <public checkout> --private <private checkout>`.
5. Commit in the private checkout with the project's no-reply identity and the same rules as in the public
   repository: no line about an AI, no name of a model or a tool, no path of the computer, "the owner" for the
   owner. No automatic check runs there, so run the commit check of the public repository by hand over your
   commits, and say so.

The format check finds two mistakes of place: a task that says private but stands inside a public checkout
("a private task must not stand in the public repository"), and a task in the private checkout that says
public. The check of every task also refuses a private task whose id is the id of a public task.

## What the tools do with a private task

Each tool treats it exactly as a public task, through the same code, with one difference: what a tool makes
of a private task is never written inside a public checkout. The converter refuses such an output folder for
the harness's task, the vetting for its results, and the pilot for its batch; paths are compared with links
followed. The pilot's summary carries the task's visibility.

## What a record may hold

The full records of a measurement of private tasks — by task, by step and by test — are kept in the private
repository, in its `records/` folder.

The public record, which goes to `bench/records`, is made by the record tool and holds, per language, numbers
summed over the private tasks of one measurement together: how many tasks and runs, the statuses as counts,
the rewards as a sum, the failed tests by kind (functional, boundary, security) as sums, the times, turns,
tokens and cost as sums, and what describes the runs rather than the tasks: the versions of the agent's
program, the model, the weekly readings, the guard, the watch of the process table and the scan for the token.
It names no task, no step and no test and gives no label that stands for a task, so a reader cannot follow
one private task from one measurement to the next. The split by task and by step is in the private record
only.

- The record tool gives a batch the public form only when its task is a public task of the repository;
  a batch of any other task gets the private form, also when its summary does not say which it is.
- It refuses to put public and private batches into one record.
- It refuses a public record of fewer than three private tasks: with one or two, the sums are one task's.
- What it cannot close: two measurements whose sets of private tasks differ by one task tell, by their
  difference, that task's numbers. Measure the private tasks as one whole set each time.

## The leak check

`python -m dodambench.private_leak --public <public checkout> --private <private checkout>` reads every file
of every private task, and the public tree as git would publish it: tracked files, and untracked files that
are not ignored. With `--range <from>..<to>` it also reads every commit of that range: every line each commit
adds, every path it adds or changes, and every file it adds whole. "Not one byte in the public repository"
holds for every commit that is pushed, not only for the tree: a line added in one commit and taken out in the
next is published. So a session that has seen private tasks runs it over its range before every push to the
public repository.

It prints counts only, never text and never a private file's name, and exits with 1 when something stands
in public:

| Count | What it is |
|---|---|
| canaries | public files, or the lines one commit adds to one file, that hold the canary of a private task |
| whole files | private files whose bytes stand whole in the public tree or among the files a commit adds |
| code | private files other than statements and the task's own `task.toml` of which at least 0.3 of their runs of 25 tokens stand in one public file, every name made one placeholder, after what stands in two or more public tasks is taken out as the format's common shape |
| prose | private statements of which at least 0.3 of their runs of 8 words stand in one public file |
| ids | public files, or the lines one commit adds to one file, in which a private task's id stands as a word |
| paths | public paths whose last part is the name of a private test file, or one of whose parts is a private task's id |
| long lines | private lines of 40 characters or more found in public; for a person to look at, it does not decide |

A `task.toml` is the format's fixed form: what is a task's own in it, its id and its canary, is counted by
ids and canaries. The two lines at 0.3 were set between two measurements made with the tool's own measure on
1 December 2026. Below: the two public sample tasks, written apart, share at most 0.09 of a file's runs of
tokens and nothing of their statements, with one task on each side so that no common shape is taken out; the
private sample against the whole public tree, with the common shape taken out, shares at most 0.018. Above: a stand-in program with its
names renamed shares 0.797 with its original, the same program with its two functions in the other order
0.626, and a stand-in statement with two words changed 0.786. The tests hold both sides.

It finds a copied file, a copied canary, copied code with renamed names, other spacing or moved lines, and a
statement copied with small changes. It cannot find a statement translated into another language, a task told
again in other words, a solution written again in another language, a test whose idea is taken but whose code
is new, text copied into two or more public tasks (it is taken for the common shape; a canary or an id in
it is still found), a merge's own resolution of a conflict, or anything it does not read: history outside the range, the
tracker, messages between sessions, a model's memory.

## Who may read private tasks

On this computer every session runs as the same user, and file permissions do not separate the processes of
one user: any session that is not confined can read the private checkout. What keeps the private tasks
private is this:

- The private checkout stands in one place only, outside every public checkout and every folder a container
  mounts from one, and nothing in the public repository names that place.
- The sessions that change the language will be started confined: under a sandbox profile of macOS that
  denies reading the private checkout, or in a container that mounts only the public checkout. Before the
  first such session starts, a test shows that a process so confined cannot read there. A second account
  of the computer for the sessions that measure would separate them by permissions; accounts are the owner's
  to make.
- The agents that solve tasks during a measurement work in a container that holds no hidden test and no
  private checkout.
- Every hidden test carries its task's canary, and the leak check finds it.
- The release of version 1.0 is judged with new private tasks that the AI changing the language never had
  the chance to see.

## What a session that has seen private tasks may write elsewhere

Anywhere outside the private repository — the public repository, its pull requests and issues, the tracker,
messages to other sessions, another company's model, any outside service — such a session writes only paths
(of the private checkout and its folders), counts, and yes or no. It does not write a private task's id,
title, statement, tests, test names, solutions, file names, canary, or what a tool printed about them; it
does not quote them, translate them or tell them in other words. Before every push to the public repository
it runs the leak check over its range of commits.

## Looking at a private task

A change of the public repository is looked at by a fresh Claude session and by a model of another company.
A private task is looked at by a fresh Claude session only, because it must not reach another company's
model. That exception is written in the private repository's README with this reason.
