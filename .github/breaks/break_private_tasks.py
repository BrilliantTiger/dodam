"""Each test of the private tasks fails on its own assertion when the line it holds is broken.

For every test in bench/tests/test_private_tasks.py this file names a line of the tools and what it is made into.
The check copies the bench folder, breaks that one line, runs the named tests in the copy and expects each named
case to fail in the test file itself (an assertion of the test or of its helper, or pytest's own failure), not by
an error raised in the tools. Before any break every named case must pass in an unbroken copy, and a case that is
skipped there or under a break holds nothing: it counts as not held. A break may change two places at once (old
and new are then two texts each); its row names the first. It prints one row for each break: the file and line,
what the line was made into, the cases and the outcome; and at the end every test function of the file that no
break made fail.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BENCH = Path(__file__).resolve().parents[2] / "bench"
FILE = "tests/test_private_tasks.py"
P, TK, PR, LK = "dodambench/places.py", "dodambench/task.py", "dodambench/pilot_record.py", "dodambench/private_leak.py"
PI, VE, CO = "dodambench/pilot.py", "dodambench/vet.py", "dodambench/convert.py"
TOOLS = ("converter", "vetting", "pilot")
PLACES = ("under a marker", "in a public checkout", "in neither", "in a public checkout through a link")
LINK = "in a public checkout through a link"


def case(test: str, *parts: str) -> tuple[str, str | None]:
    """A test function, and the case of it: the part of its id between the brackets, or None for every case."""
    return test, "-".join(parts) if parts else None


def cells(test: str, pairs, tools=None) -> list[tuple[str, str]]:
    return [case(test, f, p, *([t] if t else [])) for f, p in pairs for t in (tools or [None])]


FORMAT, TOOL, RECORD = ("test_the_format_check_by_field_and_place", "test_every_tool_by_field_and_place",
                        "test_the_record_tool_by_field_and_place")
OUT = "test_a_private_task_s_output_goes_only_to_its_own_private_checkout"
KIND = "test_each_kind_of_copy_in_the_tree_is_found_and_counted"
NOTHING = "test_an_answer_over_nothing_could_not_be_said"
PATHS = "test_a_test_file_s_name_and_an_id_in_a_path_are_two_counts_each_deciding_alone"
NAMES = "test_a_test_file_s_name_is_tried_against_the_public_folder_index_and_store"
LEAF, NAMED, KINDS = ("test_a_leaf_that_is_not_in_the_form_s_table_is_refused_and_nothing_is_written",
                      "test_a_form_that_names_a_task_is_refused_and_the_id_is_not_printed",
                      "test_a_key_that_is_not_of_its_kind_is_refused")
PIPE = "test_a_named_pipe_is_not_opened_and_could_not_be_said"
ON_PUBLIC = [("private", "in a public checkout"), ("private", LINK), ("public", LINK), ("missing", LINK),
             ("another word", LINK)]
MUST_SAY = [("public", "under a marker"), ("missing", "under a marker"), ("another word", "under a marker")]

# (what the line is made into, file, the line's text, its replacement, the cases that must fail)
BREAKS = [
    ("a private task inside a public checkout passes", P,
     "    if is_private(said, path) and public_checkout_of(path):", "    if False:",
     [case("test_a_private_task_inside_a_public_checkout_is_a_problem"), *cells(FORMAT, ON_PUBLIC),
      *cells(TOOL, ON_PUBLIC[1:], TOOLS),
      *cells(RECORD, [("private", "in a public checkout"), ("private", LINK), ("public", LINK)])]),
    ("a public task inside a public checkout is refused", P,
     "    if is_private(said, path) and public_checkout_of(path):", "    if public_checkout_of(path):",
     [case("test_a_public_task_inside_a_public_checkout_is_no_problem"),
      *cells(FORMAT, [("public", "in a public checkout")]), *cells(TOOL, [("public", "in a public checkout")], TOOLS)]),
    ("a task of the private checkout that does not say private passes", P,
     '    if private_checkouts_of(path) and said != "private":', "    if False:",
     [case("test_a_public_task_in_the_private_checkout_is_a_problem"), *cells(FORMAT, MUST_SAY),
      *cells(TOOL, MUST_SAY, TOOLS), *cells(RECORD, [("public", "under a marker")])]),
    ("a task of the private checkout must say public", P,
     '    if private_checkouts_of(path) and said != "private":', '    if private_checkouts_of(path) and said != "public":',
     [case("test_a_private_task_gets_the_diagnostics_of_the_same_task_as_public"),
      *cells(FORMAT, [("private", "under a marker")])]),
    ("a private task that stands in no private checkout passes", P,
     '    if said == "private" and not private_checkouts_of(path):', "    if False:",
     [*cells(FORMAT, [("private", "in neither")]), *cells(TOOL, [("private", "in neither")], TOOLS),
      *cells(RECORD, [("private", "in neither")])]),
    ("a task in neither checkout is refused whatever it says", P,
     '    if said == "private" and not private_checkouts_of(path):',
     "    if not private_checkouts_of(path) and not public_checkout_of(path):",
     [*cells(FORMAT, [("public", "in neither")]), *cells(TOOL, [("public", "in neither")], TOOLS)]),
    ("anything that says private is refused", P,
     '    if said == "private" and not private_checkouts_of(path):', '    if said == "private":',
     cells(RECORD, [("private", "under a marker")])),
    ("a path is asked only as resolved", P,
     "    return [given] if given == resolved else [given, resolved]", "    return [resolved]",
     [*cells(FORMAT, [("private", LINK)]), case("test_a_link_out_of_a_public_checkout_is_refused_as_given")]),
    ("an output inside a public checkout is not refused first", P,
     "    if public_checkout_of(out):\n        return refused\n", "",
     [case("test_a_link_out_of_a_public_checkout_is_refused_as_given")]),
    ("an output outside the task's private checkout is allowed", P,
     "    if len(holders) == 1 and private_checkouts_of(out) == holders and _inside(resolved, next(iter(holders))):",
     "    if True:",
     [case(OUT, where, tool) for where in ("neither place", "another private checkout") for tool in TOOLS]),
    ("an output inside the task's own private checkout is refused", P,
     "    if len(holders) == 1 and private_checkouts_of(out) == holders and _inside(resolved, next(iter(holders))):",
     "    if False:", [case(OUT, "its own private checkout", tool) for tool in TOOLS]),
    # in an image the converter's own allow-list refuses a work folder outside the private checkout: a second line,
    # so this break opens it too, and the test must fail on its own assertion
    ("a private task's work folder stands in the system's temporary folder, and the outputs' allow-list lets it", P,
     ("    if holders:\n        parent = next(iter(holders)) / WORK",
      "    if len(holders) == 1 and private_checkouts_of(out) == holders and _inside(resolved, next(iter(holders))):"),
     ("    if False:\n        parent = None", "    if True:"),
     [case("test_the_vetting_s_work_folder_of_a_private_task_stands_in_its_private_checkout")]),
    ("a private task's work folder stands at the private checkout's root, outside its ignored output folder", P,
     "        parent = next(iter(holders)) / WORK", "        parent = next(iter(holders))",
     [case("test_the_vetting_s_work_folder_of_a_private_task_stands_in_its_private_checkout")]),
    ("a public task's work folder stands in the working folder", P,
     "    folder = Path(tempfile.mkdtemp(prefix=prefix, dir=parent))",
     "    folder = Path(tempfile.mkdtemp(prefix=prefix, dir=parent or Path.home()))",
     [case("test_the_vetting_s_work_folder_of_a_public_task_stands_in_the_system_s_temporary_folder")]),
    ("the format check does not ask the two marks", TK,
     "    return found + place_problems(task)\n\n\ndef validate", "    return found\n\n\ndef validate",
     [case("test_a_private_task_inside_a_public_checkout_is_a_problem"),
      case("test_a_public_task_in_the_private_checkout_is_a_problem")]),
    ("an id of both places passes", TK, '            if entry["task"] in ids:', "            if False:",
     [case("test_a_private_task_with_the_id_of_a_public_task_is_a_problem")]),
    ("a private place without its marker is read, whatever the places answer", TK,
     "    if not places.is_private_root(private):", "    if False:",
     [case("test_a_private_place_without_its_marker_is_refused"),
      case("test_the_format_check_asks_the_places_whether_the_private_place_is_a_private_checkout")]),
    ("a private place without a tasks folder is read", TK, '    if not (private / "tasks").is_dir():', "    if False:",
     [case("test_a_private_place_without_a_tasks_folder_is_refused")]),
    ("a tasks folder with no task is taken for no private place", TK, '        hidden = _listed(private / "tasks")',
     '        hidden = _listed(private / "tasks") or None',
     [case("test_a_private_place_whose_tasks_folder_holds_no_task_says_none_was_checked")]),
    ("the check of every task is silent when no private place was given", TK,
     '            lines.append(f"{place} tasks: not given\\n")', "            pass",
     [case("test_the_check_of_every_task_says_when_the_private_place_was_not_given")]),
    ("the private place is not read", TK, '        hidden = _listed(private / "tasks")', "        hidden = []",
     [case("test_the_check_of_every_task_reads_both_places_when_given_the_private_one")]),
    ("the converter refuses no output", CO, '    refused = output_problem(task, out_root, "Harbor task")',
     "    refused = None",
     [case("test_a_link_into_a_public_checkout_is_followed"), *cells(TOOL, [("private", "under a marker")],
                                                                       ["converter"])]),
    ("the converter writes every task as public", CO, '"visibility": meta["visibility"], "canary": task.canary}),',
     '"visibility": "public", "canary": task.canary}),',
     [case("test_the_converter_writes_the_same_task_for_a_private_task_but_its_visibility")]),
    ("the vetting refuses no output", VE, '    refused = output_problem(task, out_dir, "vetting")',
     "    refused = None", cells(TOOL, [("private", "under a marker")], ["vetting"])),
    ("the vetting in an image gives a private task's judge other tests", VE,
     '                    judged = judge_in_image(image, harbor / "tests",',
     '                    judged = judge_in_image(image, harbor / ("tests" if task.meta.get("visibility") != "private" '
     'else "steps"),',
     [case("test_the_vetting_judges_a_private_task_as_the_same_task_as_public")]),
    ("a private task's judging gets another time limit", VE,
     '                                            task.limits["verifier_timeout_sec"], task)',
     '                                            task.limits["verifier_timeout_sec"] + task_is_private(task), task)',
     [case("test_the_vetting_judges_a_private_task_as_the_same_task_as_public")]),
    ("a private task's verdicts are read otherwise", VE,
     "                    result.update(ok=not found, problems=found, reward=dict(judged.reward))\n"
     "                    bounds = judged.bounds",
     "                    result.update(ok=not found or task_is_private(task), problems=found, "
     "reward=dict(judged.reward))\n                    bounds = judged.bounds",
     [case("test_the_vetting_judges_a_private_task_as_the_same_task_as_public")]),
    ("the removal of a private task's judging container is not read", VE,
     '        if subprocess.run(["docker", "rm", "--force", name], capture_output=True).returncode == 0:',
     "        if True:",
     [case("test_a_judging_container_of_a_private_task_that_cannot_be_removed_stops_the_vetting")]),
    ("a private task is judged on this machine", VE,
     "    return PRIVATE_IN_AN_IMAGE if image is None and task_is_private(task) else None", "    return None",
     [case("test_a_private_task_is_not_judged_on_this_machine_and_nothing_is_made")]),
    ("the guard's file holds a private run's entry whole", PI,
     '    if not entry.get("private_task"):\n        return entry', "    if True:\n        return entry",
     [case("test_the_guard_s_entry_of_a_private_run_holds_five_fields_when_entered_and_when_ended"),
      case("test_the_guard_s_file_holds_nothing_of_the_private_task")]),
    ("the pilot does not mark a private run's entry", PI,
     '                                 **({"private_task": True} if task_is_private(task) else {})}',
     "                                 }",
     [case("test_the_guard_s_entry_of_a_private_run_holds_five_fields_when_entered_and_when_ended"),
      case("test_the_guard_s_file_holds_nothing_of_the_private_task")]),
    ("the message of an end not recorded takes the language from what the file holds", PI,
     "err.saying(f\"The end of the {entry['language']} run was not recorded",
     "err.saying(f\"The end of the {guard_form(entry).get('language')} run was not recorded",
     [case("test_when_a_private_run_s_end_cannot_be_recorded_the_message_still_names_its_language")]),
    ("the pilot checks the format only after it made its folder", PI,
     '    refused = "; ".join(validate(task)) or output_problem(task, out_root, "pilot\'s output")',
     '    refused = output_problem(task, out_root, "pilot\'s output")',
     cells(TOOL, [("missing", "in neither"), ("missing", "in a public checkout"), ("another word", "in neither"),
                  ("another word", "in a public checkout")], ["pilot"])),
    ("the pilot refuses no output", PI,
     '    refused = "; ".join(validate(task)) or output_problem(task, out_root, "pilot\'s output")',
     '    refused = "; ".join(validate(task))',
     [*cells(TOOL, [("private", "under a marker")], ["pilot"]), case(OUT, "neither place", "pilot")]),
    ("the pilot's summary says public", PI,
     '               "visibility": "private" if task_is_private(task) else "public",',
     '               "visibility": "public",',
     [case("test_the_pilot_writes_the_tasks_visibility_and_its_own_version_into_every_summary")]),
    ("the harness is told a folder of the run outside the private checkout", PI,
     '"-e", env_type, "-o", str(jobs_dir), "--job-name", job_name,',
     '"-e", env_type, "-o", str(Path("/tmp") / jobs_dir.name), "--job-name", job_name,',
     [case("test_the_harness_s_folders_of_a_private_task_stand_in_its_private_checkout")]),
    ("the form's table gives the count of batches another kind", PR, '".run.batches": BATCHES,',
     '".run.batches": TASKS,', [case("test_the_form_s_table_names_every_leaf_with_its_kind")]),
    ("the turns of one run stand for the cell", PR, '        "turns": _sum(run["turns"] for run in runs),',
     '        "turns": _sum(run["turns"] for run in runs[:1]),',
     [case("test_the_public_record_of_private_tasks_holds_only_sums")]),
    ("the models are written as a list, and the table is not asked", PR,
     ('        "models": _by_value([r["model"] for r in runs]),',
      "        if not any(_of_its_kind(line, place) for line in lines):"),
     ('        "models": sorted({r["model"] for r in runs}),', "        if False:"),
     [case("test_no_leaf_of_the_public_form_is_a_list")]),
    ("the batches are taken in the order given", PR, '    batches.sort(key=lambda b: b[0]["started_utc"])\n', "",
     [case("test_the_same_batches_in_another_order_make_the_same_bytes")]),
    ("a leaf that the table does not name is written", PR, "        if not lines:\n",
     "        if not lines:\n            continue\n", [case(LEAF), case(NAMED, "a key below a named leaf")]),
    ("a refusal shows every key as it stands", PR, '        shown.append(key if named else "*")',
     "        shown.append(key)",
     [case(LEAF), case(NAMED, "a key below a named leaf"), case(KINDS),
      case("test_a_refusal_for_a_local_detail_shows_no_key_the_table_does_not_name")]),
    ("a key of another kind is written", PR, "        if not any(_of_its_kind(line, place) for line in lines):",
     "        if False:",
     [case(KINDS), case(NAMED, "a cell keyed by a task's id"),
      case(NAMED, "a count of the weekly stop keyed by a task's id")]),
    ("a number's key may not be one not given, nor a decimal", PR,
     'NUMBER_KEY = re.compile(rf"-?[0-9]+(?:\\.[0-9]+)?(?:e[+-][0-9]+)?|{NOT_GIVEN}")', 'NUMBER_KEY = re.compile(r"-?[0-9]+")',
     [case("test_keys_of_their_kind_and_what_the_tool_writes_for_a_value_not_given_are_written")]),
    ("a model's key may not be what the pilot writes when no model was asked for", PR,
     'MODEL_KEY = re.compile(rf"(?:{MODEL.pattern})|agent default|{NOT_GIVEN}")', "MODEL_KEY = MODEL",
     [case("test_keys_of_their_kind_and_what_the_tool_writes_for_a_value_not_given_are_written")]),
    ("the form is not searched for the tasks' ids", PR,
     "    if any(re.search(ID_WORD.format(re.escape(task)), text) for task in ids):", "    if False:",
     [case(NAMED, "a count of the models keyed by a task's id"), case(NAMED, "a value that holds an id")]),
    ("the check for local details writes the private form's keys as they stand", PR,
     '    found = problems(data, local_names(), _shown if data.get("visibility") == "private" else None)',
     "    found = problems(data, local_names())",
     [case("test_a_refusal_for_a_local_detail_shows_no_key_the_table_does_not_name")]),
    ("a private batch given both as counted and as not counted is written", PR,
     '    if {batch["started_utc"] for batch, _ in batches} & other_stamps:', "    if False:",
     [case("test_a_private_batch_given_both_as_counted_and_as_not_counted_is_refused")]),
    ("the counts by value take the runs of left-out languages", PR,
     '    runs = [r for _, r in entries if r["language"] in published]', "    runs = [r for _, r in entries]",
     [case("test_the_counts_by_value_of_the_runs_count_the_measurement_s_runs_only")]),
    ("a batch whose runs are all left out is counted", PR,
     '    counted = [b for b, batch_runs in batches if any(r["language"] in published for r in batch_runs)]',
     "    counted = [b for b, _ in batches]",
     [case("test_a_batch_whose_runs_are_all_left_out_is_in_no_count_but_the_clock_and_the_week_s_readings_may_come_from_it")]),
    ("two batches of the same second go on", PR, '    if len({b[0]["started_utc"] for b in batches}) < len(batches):',
     "    if False:", [case("test_two_batches_that_started_in_the_same_second_are_refused_in_either_order")]),
    ("the record's date is the first batch's task, and the form is not searched for ids", PR,
     ('        "date_utc": batches[0][0]["started_utc"][:10],',
      "    if any(re.search(ID_WORD.format(re.escape(task)), text) for task in ids):"),
     ('        "date_utc": batches[0][0]["task"],', "    if False:"),
     [case("test_the_same_batches_with_their_ids_exchanged_make_the_same_bytes")]),
    ("a language of one task is written", PR,
     '                 if len({task for task, r in entries if r["language"] == lang}) >= MIN_PRIVATE_TASKS]',
     '                 if len({task for task, r in entries if r["language"] == lang}) >= 1]',
     [case("test_a_language_run_by_fewer_than_three_tasks_is_left_out")]),
    ("a measurement with no language of three is written", PR, "    if not published:", "    if False:",
     [case("test_a_measurement_with_no_language_of_three_tasks_gets_no_public_record")]),
    ("a measurement of fewer than three tasks goes on", PR,
     "    if len({task for task, _ in entries}) < MIN_PRIVATE_TASKS:", "    if False:",
     [case("test_a_measurement_of_fewer_than_three_private_tasks_gets_no_public_record")]),
    ("each value is counted once", PR, "        found[key] = found.get(key, 0) + 1", "        found[key] = 1",
     [case("test_values_that_differ_between_batches_are_counted_by_value")]),
    ("the week's last reading is the first batch's", PR,
     '        "weekly_percent_after_the_last_run": _weekly(last[-1], "after") if last else None,',
     '        "weekly_percent_after_the_last_run": _weekly(first[-1], "after") if last else None,',
     [case("test_the_week_s_reading_stands_once_for_the_measurement_and_in_no_cell")]),
    ("a summary from before the mark says public", PR, '        said = "public" if public else "private"',
     '        said = "public"',
     [case("test_a_batch_without_a_visibility_from_before_the_mark_is_private_unless_its_task_is_public")]),
    ("a summary of this version without its mark passes", PR,
     '    if "summary_schema" in summary and said is None:', "    if False:",
     [case("test_a_summary_of_this_version_without_a_visibility_is_refused"),
      *cells(RECORD, [("missing", place) for place in PLACES])]),
    ("a visibility of another word passes", PR, '    if said not in (None, "public", "private"):', "    if False:",
     cells(RECORD, [("another word", place) for place in PLACES])),
    ("a batch that says public for a task that is not public passes", PR,
     '    if said == "public" and not public:', "    if False:",
     [case("test_a_batch_that_says_public_for_a_task_that_is_not_public_is_refused"),
      *cells(RECORD, [("public", "in a public checkout"), ("public", "in neither")])]),
    ("public and private batches go into one record", PR, "    if len(forms) > 1:", "    if False:",
     [case("test_public_and_private_batches_never_go_into_one_record")]),
    # the leak check
    ("the store is listed but not read", LK,
     '                if kind == "blob":\n                    self.blob_ids.add(sha)\n            part.read += 1',
     '                if kind == "blob":\n                    self.blob_ids.add(sha)\n            part.read += 0',
     [case("test_a_clean_public_checkout_holds_nothing_of_the_private_tasks")]),
    ("a figure of a private file is printed", LK, '              "private_files_at_half_the_line": half,',
     '              "highest_code_share": 0.0, "private_files_at_half_the_line": half,',
     [case("test_the_tool_prints_counts_and_its_answer_and_no_figure_of_a_private_file")]),
    ("the tool is silent that the common shape was not taken out", LK,
     '        print("the form\'s common shape is not taken out: no range was given")', "        pass",
     [case("test_without_a_range_the_form_s_common_shape_is_not_taken_out_and_the_tool_says_so")]),
    ("no canary is found", LK, "        return any(c in v for v in views for c in self.canaries)", "        return False",
     [(KIND, "canaries]"), case("test_a_file_that_is_not_text_is_searched_for_canaries_and_counted"),
      case("test_an_ignored_file_is_read"), case("test_a_line_added_in_one_commit_and_taken_out_in_the_next_is_found_in_the_range"),
      case("test_a_line_that_begins_like_a_header_of_a_patch_is_read_in_the_range"),
      case("test_a_merge_s_own_lines_are_read_in_the_range"), case("test_a_commit_s_message_in_the_range_is_read")]),
    ("no whole file is found", LK, "        whole += digest in public.hashes or blob_id(data) in public.blob_ids",
     "        whole += 0", [(KIND, "whole_files]")]),
    ("no likeness decides", LK, "        if best >= line:", "        if False:",
     [(KIND, "code_files]"), (KIND, "prose_files]"),
      case("test_the_common_shape_is_taken_from_the_tree_the_range_starts_from")]),
    ("no id is found in a text", LK, "        return any(r.search(v) for v in views for r in self.ids)",
     "        return False", [(KIND, "ids]"), case("test_a_commit_s_message_is_read")]),
    ("a statement shares enough with any text at all", LK, "PROSE_SHARE = 0.3", "PROSE_SHARE = 0.0",
     [case("test_a_translated_statement_is_not_found")]),
    ("a code file shares enough with what two samples share", LK, "CODE_SHARE = 0.3", "CODE_SHARE = 0.05",
     [case("test_the_two_public_samples_do_not_count_as_copies_of_each_other")]),
    ("a test file's name in a path is not found", LK, "        return Path(path).name in self.test_names",
     "        return False",
     [case(PATHS, "a test file's name"), case(NAMES, "in an ignored file"), case(NAMES, "in a tree of the store only")]),
    ("any name is a test file's name", LK, "        return Path(path).name in self.test_names", "        return True",
     [case(PATHS, "an id"), case(NAMES, "nowhere")]),
    ("an id counts in a path only as a whole part", LK,
     "        return any(r.search(path) for r in self.id_texts)",
     "        return any(r.fullmatch(part) for r in self.id_texts for part in Path(path).parts)",
     [case(PATHS, "an id")]),
    ("a test file's name is counted with the ids", LK,
     "        if self.searcher.test_name(path):\n            part.names.add(path)",
     "        if self.searcher.test_name(path):\n            part.paths.add(path)",
     [case(PATHS, "a test file's name"), case(NAMES, "in an ignored file"), case(NAMES, "in a tree of the store only")]),
    ("a test file's name does not decide", LK, '"ids", "paths", "test_file_names",', '"ids", "paths",',
     [case(PATHS, "a test file's name")]),
    ("the two counts of paths are not both printed", LK,
     "          f\"paths with an id {counts['paths']}, names of private test files {counts['test_file_names']}, \"",
     "          f\"paths with an id {counts['paths']}, \"", [case(PATHS)]),
    ("a tried name is never found", LK, '"name_stands_in_public", lambda part: part.names)',
     '"name_stands_in_public", lambda part: False)',
     [case(NAMES, "in an ignored file"), case(NAMES, "in a tree of the store only")]),
    ("a try reads a part of the public checkout", LK,
     "    if not places.is_public_root(public_root):\n        return {key: None",
     "    if False:\n        return {key: None", [case("test_a_try_over_a_part_of_the_public_checkout_could_not_say")]),
    ("the check reads a part of the public checkout", LK,
     "    if not places.is_public_root(public_root):\n        return _nothing(NOT_PUBLIC_ROOT)",
     "    if False:\n        return _nothing(NOT_PUBLIC_ROOT)",
     [case("test_the_leak_check_over_a_part_of_the_public_checkout_could_not_say"),
      case("test_the_leak_check_asks_the_places_what_each_side_is", "public")]),
    ("an ignored folder is left out of the folder", LK, '                if not rel and entry.name == ".git":',
     '                if not rel and entry.name in (".git", "out"):', [case("test_an_ignored_file_is_read")]),
    ("an ignored file is measured for likeness", LK,
     "                        self._piece(part, data, name, measured=not is_ignored(name))",
     "                        self._piece(part, data, name, measured=True)",
     [case("test_an_ignored_file_is_not_measured_for_likeness")]),
    ("the index is taken for the folder", LK, "                if folder.get(name) == sha.decode():",
     "                if True:",
     [case("test_a_file_that_is_staged_and_taken_out_of_the_work_tree_only_is_read"),
      case("test_a_file_that_is_staged_and_then_changed_is_read_as_staged")]),
    ("the store's objects are not searched", LK,
     "            else:\n                self._piece(part, data, None)\n                if kind == \"blob\":",
     "            else:\n                pass\n                if kind == \"blob\":",
     [case("test_a_stash_is_read"), case("test_a_dropped_commit_is_read"), case("test_a_commit_s_message_is_read")]),
    ("a file that is not text is not counted", LK, "        part.not_text += not text", "        part.not_text += 0",
     [case("test_a_file_that_is_not_text_is_searched_for_canaries_and_counted"),
      case("test_a_file_that_is_not_text_and_holds_nothing_does_not_make_the_answer_could_not_say")]),
    ("a file of UTF-16 is not read as that text", LK,
     '            found.append(data.decode("utf-16").encode("utf-8"))', "            pass",
     [case("test_a_file_of_utf_16_is_searched_as_that_text")]),
    ("a link in the folder is read as a file", LK, "                    if entry.is_symlink():",
     "                    if False:", [case("test_a_tracked_link_counts_as_a_path_and_its_target_is_read")]),
    ("the range's paths are not counted", LK, '                "paths": len(self.paths), "test_file_names"',
     '                "paths": 0 if self.name == "range" else len(self.paths), "test_file_names"',
     [case("test_a_file_that_is_not_text_in_the_range_counts_its_path_and_its_bytes"),
      case("test_an_empty_file_in_the_range_counts_its_path")]),
    ("a merge is left out of the range", LK, '"rev-list", "--objects", span,', '"rev-list", "--objects", "--no-merges", span,',
     [case("test_a_merge_s_own_lines_are_read_in_the_range")]),
    ("the common shape is taken from the tree the range ends at", LK,
     "        common_code, common_prose, common_whole = form_of_the_start(start_tree(public_root, span))",
     "        common_code, common_prose, common_whole = form_of_the_start(start_tree(public_root, 'HEAD..HEAD'))",
     [case("test_the_common_shape_is_taken_from_the_tree_the_range_starts_from")]),
    ("an empty private file is not the form's", LK, "        if not data or digest in common_whole:",
     "        if digest in common_whole:", [case("test_an_empty_private_file_is_the_form_s_and_decides_nothing")]),
    ("a file in two public tasks is not the form's", LK,
     "    return twice(code), twice(prose), twice(whole)", "    return twice(code), twice(prose), set()",
     [case("test_a_private_file_whole_in_two_public_tasks_of_the_start_is_the_form_s_and_decides_nothing")]),
    ("the range's failure says something else", LK, 'what="the range could not be read").decode()\n        lines',
     'what="the range failed").decode()\n        lines', [case("test_a_range_that_does_not_exist_could_not_be_said")]),
    ("a private folder that cannot be read is not counted", LK,
     '        except OSError:\n            self.part.not_read["folders_not_read"] += 1',
     "        except OSError:\n            pass",
     [case("test_a_private_place_that_cannot_be_read_could_not_be_said", "a folder", "folders_not_read")]),
    ("a private file that cannot be read is not counted", LK,
     '            except OSError:\n                self.part.not_read["files_not_read"] += 1',
     "            except OSError:\n                pass",
     [case("test_a_private_place_that_cannot_be_read_could_not_be_said", "a file", "files_not_read")]),
    ("a public folder that cannot be read is not counted", LK,
     '            except OSError:\n                part.not_read["folders_not_read"] += 1',
     "            except OSError:\n                pass",
     [case("test_a_public_place_that_cannot_be_read_could_not_be_said", "a folder", "folders_not_read"),
      case(NAMES, "a folder that cannot be read")]),
    ("a public file that cannot be read is not counted", LK,
     '                except OSError:\n                    part.not_read["files_not_read"] += 1',
     "                except OSError:\n                    pass",
     [case("test_a_public_place_that_cannot_be_read_could_not_be_said", "a file", "files_not_read")]),
    ("a public name that is not UTF-8 is not counted", LK,
     '                except UnicodeEncodeError:\n                    part.not_read["names_not_decoded"] += 1',
     "                except UnicodeEncodeError:\n                    pass",
     [case("test_a_public_name_that_cannot_be_decoded_could_not_be_said")]),
    ("a link in a private task is not counted", LK,
     '            if entry.is_symlink():\n                self.part.listed += 1\n                self.part.not_read["links_not_followed"] += 1\n                continue',
     "            if entry.is_symlink():\n                self.part.listed += 1\n                continue",
     [case("test_a_link_in_a_private_task_could_not_be_said")]),
    *[(f"the answer over nothing does not see: {reason}", LK, line, "    if False:", [(NOTHING, f"{made}-{reason}")])
      for made, reason, line in (
          ("one_folder", "one_folder_for_both", "    if public_root.resolve() == private_root.resolve():"),
          ("no_tasks_folder", "no_private_tasks_folder", '    if not (private_root / "tasks").is_dir():'),
          ("a_marker_in_public", "public_has_a_marker", "    if places.private_checkouts_of(public_root):"),
          ("no_task", "no_private_task", "    if not hidden.ids and not hidden.part.not_read:"),
          ("no_public_file", "no_public_file", '    if not public.parts["folder"].listed:'))],
    ("the private side is read when it is not the root of a private checkout", LK,
     "    if not places.is_private_root(private_root):", "    if False:",
     [(NOTHING, "no_marker-private_is_not_the_root_of_a_private_checkout"),
      case("test_the_leak_check_with_a_folder_inside_the_private_checkout_could_not_say"),
      case("test_the_leak_check_asks_the_places_what_each_side_is", "private")]),
    ("a tried id is never found", LK, '"id_stands_in_public",\n                lambda part: part.ids or part.paths)',
     '"id_stands_in_public",\n                lambda part: False)',
     [case("test_an_id_is_tried_against_the_public_folder_and_store_before_it_is_taken")]),
    ("a named pipe in the public folder is opened", LK, "                    elif not entry.is_file(follow_symlinks=False):",
     "                    elif False:",
     [case(PIPE, "the leak check"), case(PIPE, "the id's try"), case(PIPE, "the name's try")]),
    ("a named pipe in a private task is opened", LK, "                if not entry.is_file(follow_symlinks=False):",
     "                if False:", [case(PIPE, "the leak check, in a private task")]),
    ("an empty id is tried", LK, "    if a.try_id is not None and not a.try_id:", "    if False:",
     [case("test_the_id_s_try_refuses_an_empty_id")]),
    ("the leak check prints the private test files' names", LK, "    hidden = Private(private_root)\n",
     "    hidden = Private(private_root)\n    print(sorted(hidden.test_names), file=sys.stderr)\n",
     [case("test_a_file_that_is_not_text_is_searched_for_canaries_and_counted"),
      case("test_a_file_of_utf_16_is_searched_as_that_text"),
      case("test_an_empty_private_file_is_the_form_s_and_decides_nothing"),
      case(PATHS), case(NOTHING, "no_public_file", "no_public_file")]),
    ("the leak check prints the private tasks' ids before it asks anything", LK,
     "    if public_root.resolve() == private_root.resolve():\n",
     '    print(sorted(p.name for p in (private_root / "tasks").glob("*")), file=sys.stderr)\n'
     "    if public_root.resolve() == private_root.resolve():\n",
     [case(NOTHING, "no_marker", "private_is_not_the_root_of_a_private_checkout"),
      case(NOTHING, "a_marker_in_public", "public_has_a_marker"),
      case(NOTHING, "no_public_file", "no_public_file")]),
    ("long lines decide", LK, '            "links_into_private")', '            "links_into_private", "long_lines")',
    [case("test_the_count_of_long_lines_is_outside_the_yes_or_no_and_says_so")]),
]


def copy(folder: Path) -> Path:
    """The bench folder, copied into a folder of its own: the pilot refuses a token file inside the repository,
    and the tests' temporary folders stand beside the copy, not in it."""
    target = folder / "repo" / "bench"
    shutil.copytree(BENCH, target, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", ".venv",
                                                                   ".harbor-venv", "out", "vet-out", ".cache"))
    return target


def run(bench: Path, functions: list[str], report: Path) -> dict[str, tuple[str, str]]:
    """Each case's outcome: passed, or failed with where it failed."""
    subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                    f"--junitxml={report}", f"--basetemp={report.parent / 'tmp'}",
                    *[f"{FILE}::{f}" for f in functions]], cwd=bench, capture_output=True, text=True)
    found = {}
    for one in ET.parse(report).getroot().iter("testcase"):
        name = one.get("name")
        bad = one.find("failure") if one.find("failure") is not None else one.find("error")
        if bad is None:
            found[name] = ("passed", "") if one.find("skipped") is None else ("skipped", "")
            continue
        tail = [line for line in (bad.text or "").splitlines() if line.startswith(("tests/", "dodambench/"))]
        found[name] = ("failed", tail[-1] if tail else (bad.get("message") or "")[:120])
    return found


def chosen(found: dict, test: str, part: str | None) -> list[str]:
    """The cases of a test: all of them, the one whose id is `part`, or with a part that ends in "]" those whose id
    ends so."""
    if part is None:
        return [name for name in found if name == test or name.startswith(test + "[")]
    if part.endswith("]"):
        return [name for name in found if name.startswith(test + "[") and name.endswith(part)]
    return [name for name in found if name == f"{test}[{part}]"]


def own(where: str) -> bool:
    return where.startswith(FILE + ":") and where.rstrip().endswith(("AssertionError", "Failed"))


def one_break(n: int, row) -> tuple[bool, str]:
    what, file, old, new, wanted = row
    with tempfile.TemporaryDirectory(prefix="dodam-private-break-") as tmp:
        bench = copy(Path(tmp))
        path = bench / file
        text = path.read_text(encoding="utf-8")
        olds, news = (old, new) if isinstance(old, tuple) else ((old,), (new,))
        if any(text.count(one) != 1 for one in olds):
            return False, f"{n:2} {file}: a line is not there once ({[text.count(one) for one in olds]})"
        line = text[:text.index(olds[0])].count("\n") + 1
        for one, made in zip(olds, news):
            text = text.replace(one, made)
        path.write_text(text, encoding="utf-8")
        (Path(tmp) / "r").mkdir()
        found = run(bench, sorted({t for t, _ in wanted}), Path(tmp) / "r" / "report.xml")
    bad = []
    for test, part in wanted:
        names = chosen(found, test, part)
        if not names:
            bad.append(f"no case {test} {part or ''}")
        for name in names:
            state, where = found[name]
            if state != "failed" or not own(where):  # a skipped case holds nothing
                bad.append(f"{name}: {state} {where}")
    first = new[0] if isinstance(new, tuple) else new
    shown = (first.splitlines()[0] if first else "(taken out)") + (" (and a second place)" if isinstance(new, tuple)
                                                                   else "")
    head = f"{n:2} {file}:{line} | {what} | made into: {shown.strip()[:90]} | cases {sum(len(chosen(found, t, p)) for t, p in wanted)}"
    skipped = sum(found[name][0] == "skipped" for t, p in wanted for name in chosen(found, t, p))
    return not bad, head + (f" | skipped here {skipped}" if skipped else "") + (" | FAILS ON ITS OWN ASSERTION" if not bad
                                                                                   else " | NOT HELD: " + "; ".join(bad[:4]))


def main() -> int:
    every = sorted({t for *_, wanted in BREAKS for t, _ in wanted})
    with tempfile.TemporaryDirectory(prefix="dodam-private-whole-") as tmp:
        bench = copy(Path(tmp))
        (Path(tmp) / "r").mkdir()
        found = run(bench, every, Path(tmp) / "r" / "report.xml")
    unbroken = [f"{name}: {state} {where}" for name, (state, where) in found.items() if state != "passed"]
    if unbroken:
        print("before any break these cases do not pass:\n  " + "\n  ".join(unbroken))
        return 1
    source = (BENCH / FILE).read_text(encoding="utf-8")
    functions = sorted(line[4:line.index("(")] for line in source.splitlines() if line.startswith("def test_"))
    held_by = {t for *_, wanted in BREAKS for t, _ in wanted}
    passed = sum(state == "passed" for state, _ in found.values())
    print(f"{passed} cases of {len(every)} tests pass unbroken, none skipped; {len(BREAKS)} breaks")
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda nr: one_break(*nr), enumerate(BREAKS, 1)))
    for _, row in results:
        print(row)
    missing = [f for f in functions if f not in held_by]
    if missing:
        print("tests that no break holds:\n  " + "\n  ".join(missing))
    return 0 if all(ok for ok, _ in results) and not missing else 1


if __name__ == "__main__":
    raise SystemExit(main())
