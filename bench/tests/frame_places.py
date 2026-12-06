"""The closed list of places in the repository that name a container tool or the container machine: every
function, class or top of a tracked Python, shell or workflow file in which such a name appears, with the reason it
is there. A new place fails the lock until it is entered here with its reason."""

PLACES: dict[tuple[str, str], str] = {
    ('bench/tests/conftest.py', '<top>'):
        "names the tools that every test is refused, for the stand-ins that refuse them; starts nothing",
    ('bench/tests/conftest.py', 'need'):
        "asks through the frame's run whether an image is there, for a test that took the real tools",
    ('bench/tests/conftest.py', 'real_tools'):
        "the one fixture that gives a test the real tools: it asks through the frame's run whether the daemon answers",
    ('bench/tests/frame_places.py', '<top>'):
        'this list itself, whose reasons name the container tool',
    ('.github/workflows/ci.yml', '<file>'):
        "the automatic check builds the image (the one step outside the frame) and runs the jobs that start containers under the frame's refusing command",
    ('bench/dodambench/convert.py', 'to_harbor'):
        "names the image of a task for Harbor's own file, the docker_image key; starts nothing",
    ('bench/dodambench/frame.py', '<top>'):
        'the frame itself: the one place that reads, checks, writes and starts container commands',
    ('bench/dodambench/frame.py', '_docker'):
        'the frame itself: the one place that reads, checks, writes and starts container commands',
    ('bench/dodambench/frame.py', '_start'):
        'the frame itself: the one place that reads, checks, writes and starts container commands',
    ('bench/dodambench/frame.py', 'env'):
        'the frame itself: the one place that reads, checks, writes and starts container commands',
    ('bench/dodambench/frame.py', 'give_space_back'):
        'the frame itself: the one place that reads, checks, writes and starts container commands',
    ('bench/dodambench/frame.py', 'open'):
        'the frame itself: the one place that reads, checks, writes and starts container commands',
    ('bench/dodambench/frame.py', 'read_command'):
        'the frame itself: the one place that reads, checks, writes and starts container commands',
    ('bench/dodambench/frame.py', 'run'):
        'the frame itself: the one place that reads, checks, writes and starts container commands',
    ('bench/dodambench/frame.py', 'shim'):
        'the frame itself: the one place that reads, checks, writes and starts container commands',
    ('bench/dodambench/harbor_patch.py', '<top>'):
        "names the files of Harbor's docker environment that the patch changes; starts nothing",
    ('bench/dodambench/pilot.py', '_by_project'):
        "the pilot's named exception: lists Harbor's compose containers by their compose project, which carry no mark of the frame",
    ('bench/dodambench/pilot.py', 'harbor_command'):
        "names Harbor's docker environment on Harbor's command line; Harbor starts its containers through compose, the pilot's named exception",
    ('bench/dodambench/pilot.py', '_docker'):
        "the pilot's own calls outside the table (whether an image is there; Harbor's compose containers, which carry no mark of the frame, listed and removed by their compose projects inside the frame's batch): the tool at the frame's fixed place, with the frame's environment",
    ('bench/dodambench/vet.py', 'docker_create_cmd'):
        "writes the words of the vetting tool's container, which go to the frame's run only",
    ('bench/dodambench/vet.py', 'judge_in_image'):
        "every container command of the vetting tool goes through the frame's run",
    ('bench/dodambench/vet.py', 'machine_memory_mb'):
        "asks the container machine's memory through the frame's run",
    ('bench/experiments/cli_separation.py', 'in_container'):
        "the experiment's container commands go through the frame's run",
    ('bench/experiments/memory_overshoot.py', 'judged'):
        "the experiment's container commands go through the frame's run",
    ('bench/experiments/removal_time.py', 'main'):
        "the experiment's container commands go through the frame's run",
    ('bench/tests/frame_standins.py', '<top>'):
        "stand-ins for the container tool and the container machine in the frame's tests; start nothing",
    ('bench/tests/frame_standins.py', '__init__'):
        "stand-ins for the container tool and the container machine in the frame's tests; start nothing",
    ('bench/tests/frame_standins.py', 'machine_calls'):
        "stand-ins for the container tool and the container machine in the frame's tests; start nothing",
    ('bench/tests/frame_standins.py', 'tools'):
        "stand-ins for the container tool and the container machine in the frame's tests; start nothing",
    ('bench/tests/harbor_exec_probe.py', '<top>'):
        "builds Harbor's docker command without starting it, for the leak test",
    ('bench/tests/harbor_uses_probe.py', 'build_lock'):
        "reads which lock Harbor's docker environment uses, without starting it",
    ('bench/tests/test_cli_convert.py', '<top>'):
        "compares the converter's and the vetting tool's commands word for word; starts nothing",
    ('bench/tests/test_cli_convert.py', 'test_a_command_line_task_carries_its_caps_onto_the_path_the_measurement_uses'):
        "compares the converter's and the vetting tool's commands word for word; starts nothing",
    ('bench/tests/test_cli_convert.py', 'test_a_web_task_carries_its_caps_onto_the_path_the_measurement_uses'):
        "compares the converter's and the vetting tool's commands word for word; starts nothing",
    ('bench/tests/test_cli_convert.py', 'test_a_web_task_converts_as_before_and_is_vetted_in_a_capped_container'):
        "compares the converter's and the vetting tool's commands word for word; starts nothing",
    ('bench/tests/test_cli_convert.py', 'test_hidden_tests_and_the_case_runner_go_to_the_verifier_only'):
        "compares the converter's and the vetting tool's commands word for word; starts nothing",
    ('bench/tests/test_cli_isolation.py', 'in_the_image'):
        "every container command of the judge's container tests goes through the frame's run or popen",
    ('bench/tests/test_cli_isolation.py', 'reader_command'):
        "writes the words of the judge's helper, which go to the frame's run only, with its machine folders named by keyword",
    ('bench/tests/test_cli_isolation.py', 'spy'):
        "watches the vetting tool's commands on their way to the frame's run",
    ('bench/tests/test_cli_isolation.py', 'test_what_one_case_reads_of_what_the_container_was_given_shows_nothing_to_the_next'):
        "its volume and container go through the frame's run",
    ('bench/tests/test_cli_judge.py', 'test_the_tests_helper_is_given_the_judged_containers_folder_and_nothing_else_of_the_machine'):
        "compares the helper's command word for word; starts nothing",
    ('bench/tests/test_cli_runtimes.py', 'test_no_helper_may_be_named_like_a_module_of_the_judges_python'):
        "its container goes through the frame's run",
    ('bench/tests/test_frame.py', '<top>'):
        "the frame's own tests, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame.py', 'shim'):
        "the frame's own tests, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame.py', 'started'):
        "the frame's own tests, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame.py', 'test_a_batch_stops_itself_when_a_reading_crosses_its_line'):
        "the frame's own tests, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame.py', 'test_a_container_whose_id_never_reached_its_file_is_found_by_the_exact_mark_of_the_run'):
        "the frame's own tests, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame.py', 'test_a_named_volume_made_through_the_frame_is_removed_with_it_and_no_other'):
        "the frame's own tests, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame.py', 'test_a_process_inside_a_frame_run_joins_that_batch_and_waits_for_no_lock'):
        "the frame's own tests, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame.py', 'test_naming_another_run_in_the_environment_does_not_let_a_process_into_it'):
        "the frame's own tests, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame.py', 'test_the_container_calls_of_one_process_are_one_batch_until_it_is_closed'):
        "the frame's own tests, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame.py', 'test_the_container_command_of_a_frame_run_works_with_an_environment_of_its_own'):
        "the frame's own tests, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_kinds.py', 'test_a_volume_named_on_a_start_is_asked_for_the_batchs_mark'):
        "the frame's tests by kind, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_kinds.py', 'test_a_volume_whose_name_is_taken_is_not_made_again'):
        "the frame's tests by kind, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_kinds.py', 'test_no_refusal_ends_in_a_traceback'):
        "the frame's tests by kind, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_kinds.py', 'test_space_is_given_back_when_the_batch_made_a_container_whatever_its_files_hold'):
        "the frame's tests by kind, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_kinds.py', 'test_the_command_on_the_path_starts_nothing_for_a_batch_whose_process_is_gone'):
        "the frame's tests by kind, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_kinds.py', 'test_the_pilots_own_calls_reach_the_tool_by_its_fixed_path_with_the_built_environment'):
        "the frame's tests by kind, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_kinds.py', 'test_the_tool_is_started_with_an_environment_built_from_fixed_parts'):
        "the frame's tests by kind, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_kinds.py', 'test_what_no_start_of_the_repository_uses_is_not_in_the_table'):
        "the frame's tests by kind, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_kinds.py', 'test_what_only_code_may_pass_the_command_on_the_path_refuses'):
        "the frame's tests by kind, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_kinds.py', 'test_the_attack_template_asks_only_for_what_the_table_passes'):
        "reads the attack template's words about containers; starts nothing",
    ('bench/tests/test_frame_kinds.py', 'test_a_link_in_the_folder_a_copy_writes_into_does_not_lead_out_of_it'):
        "the frame's tests by kind, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_kinds.py', 'test_code_gives_the_strict_folder_that_the_command_on_the_path_may_not'):
        "the frame's tests by kind, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_kinds.py', 'test_every_start_the_frame_writes_fetches_no_image'):
        "the frame's tests by kind, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_kinds.py', 'test_every_start_the_frame_writes_has_no_network'):
        "the frame's tests by kind, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_kinds.py', 'test_the_command_on_the_path_caps_every_start'):
        "the frame's tests by kind, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_kinds.py', 'test_no_folder_named_on_a_call_has_a_tools_own_folder_on_its_way'):
        "names the folders the tools keep their settings in, to see that no folder on whose way one stands is named; starts nothing",
    ('bench/tests/test_frame_kinds.py', 'test_the_breaking_rule_finds_the_places_written_here'):
        "names places in the frame and the pilot that the breaking rule must find; starts nothing",
    ('bench/tests/test_gemini.py', 'test_the_jobs_own_removal_reaches_the_container_tool_by_the_frames_fixed_place_and_not_by_the_path'):
        "a stand-in container tool for the Gemini job's tests, and a container command on the path that must never run; starts nothing",
    ('bench/tests/test_frame_table.py', '<top>'):
        "the tests of the frame's table, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_table.py', 'made'):
        "the tests of the frame's table, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_table.py', 'test_a_command_that_names_a_container_or_a_volume_passes_only_for_the_batchs_own'):
        "the tests of the frame's table, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_table.py', 'test_a_folder_named_on_the_call_is_a_work_tree_or_a_folder_below_the_temporary_area_and_nothing_wider'):
        "the tests of the frame's table, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_table.py', 'test_a_named_volume_passes_only_when_the_batch_made_it'):
        "the tests of the frame's table, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_table.py', 'test_a_runs_record_stays_while_one_of_its_volumes_could_not_be_removed'):
        "the tests of the frame's table, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_table.py', 'test_a_stopped_batch_starts_nothing_by_any_way'):
        "the tests of the frame's table, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_table.py', 'test_a_volume_is_written_as_it_was_read_and_only_ro_or_rw_follow_it'):
        "the tests of the frame's table, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_table.py', 'test_copying_keeps_a_trailing_dot_and_checks_the_side_of_this_computer'):
        "the tests of the frame's table, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_table.py', 'test_every_row_of_the_table_is_written_from_what_was_read_and_reads_back_the_same'):
        "the tests of the frame's table, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_table.py', 'test_folders_of_the_container_machine_are_named_by_keyword_for_a_container_of_this_batch_only'):
        "the tests of the frame's table, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_table.py', 'test_in_the_automatic_check_the_command_on_the_path_refuses_every_call'):
        "the tests of the frame's table, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_table.py', 'test_no_file_in_the_run_folder_lets_a_command_pass_its_check'):
        "the tests of the frame's table, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_table.py', 'test_no_word_reaches_the_tool_that_was_not_written_from_the_table'):
        "the tests of the frame's table, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_table.py', 'test_several_names_are_each_confirmed_and_written_after_a_double_dash'):
        "the tests of the frame's table, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_table.py', 'test_the_code_starts_the_tool_by_its_fixed_path_not_by_the_path'):
        "the tests of the frame's table, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_table.py', 'test_the_home_folder_is_the_accounts_and_not_what_the_environment_says'):
        "the tests of the frame's table, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_table.py', 'test_the_tool_is_started_without_what_would_point_it_at_another_daemon'):
        "the tests of the frame's table, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_table.py', 'test_what_the_table_does_not_have_is_refused_and_never_reaches_the_tool'):
        "the tests of the frame's table, whose commands reach a stand-in through the frame",
    ('bench/tests/test_gemini.py', '<top>'):
        "a stand-in container tool for the Gemini job's tests and the frame's settings for them; starts nothing",
    ('bench/tests/test_gemini.py', '__init__'):
        "a stand-in container tool for the Gemini job's tests and the frame's settings for them; starts nothing",
    ('bench/tests/test_gemini.py', 'test_the_containers_of_an_attack_run_are_removed_by_its_own_label_only'):
        "a stand-in container tool for the Gemini job's tests and the frame's settings for them; starts nothing",
    ('bench/tests/test_gemini.py', 'world'):
        "a stand-in container tool for the Gemini job's tests and the frame's settings for them; starts nothing",
    ('bench/tests/test_gemini.py', 'write_settings'):
        "a stand-in container tool for the Gemini job's tests and the frame's settings for them; starts nothing",
    ('bench/tests/test_harbor_patch.py', '<top>'):
        "names Harbor's docker files and a stand-in of them for the patch's tests; starts nothing",
    ('bench/tests/test_harbor_patch.py', 'fake_install'):
        "names Harbor's docker files and a stand-in of them for the patch's tests; starts nothing",
    ('bench/tests/test_harbor_patch.py', 'target_of'):
        "names Harbor's docker files and a stand-in of them for the patch's tests; starts nothing",
    ('bench/tests/test_harbor_patch.py', 'test_an_entry_script_that_changes_what_harbor_runs_is_refused'):
        "names Harbor's docker files and a stand-in of them for the patch's tests; starts nothing",
    ('bench/tests/test_pilot.py', '<top>'):
        "a stand-in Harbor and stand-in compose containers for the pilot's tests; starts nothing",
    ('bench/tests/test_pilot.py', '__call__'):
        "a stand-in Harbor and stand-in compose containers for the pilot's tests; starts nothing",
    ('bench/tests/test_pilot.py', 'remove'):
        "a stand-in Harbor and stand-in compose containers for the pilot's tests; starts nothing",
    ('bench/tests/test_proctable.py', '<top>'):
        "process tables written as text for the process watch's tests; starts nothing",
    ('bench/tests/test_proctable.py', 'tables'):
        "process tables written as text for the process watch's tests; starts nothing",
    ('bench/tests/test_proctable.py', 'test_the_processes_whose_command_line_holds_the_token_are_found'):
        "process tables written as text for the process watch's tests; starts nothing",
    ('bench/tests/test_protection_parts.py', 'test_the_parts_job_is_exactly_this_text'):
        "holds the whole text of the parts job, whose step builds the image and runs the check under the frame's refusing command; starts nothing",
    ('bench/tests/test_protection_parts.py', 'test_the_parts_job_runs_every_part_once_and_each_leg_passes_its_own_part'):
        "reads the parts job's step that builds the image; starts nothing",
    ('bench/tests/test_vet.py', 'fake_docker'):
        'a stand-in container tool given to the frame, and commands compared word for word; starts nothing real',
    ('bench/tests/test_vet.py', 'run'):
        'a stand-in container tool given to the frame, and commands compared word for word; starts nothing real',
    ('bench/tests/test_vet.py', 'test_image_judge_runs_the_verifier_judge_without_network'):
        'a stand-in container tool given to the frame, and commands compared word for word; starts nothing real',
    ('tools/desk/check_lock.py', 'judge'):
        'names the container tool among the programs the desk may not start; starts nothing',
    ('tools/gemini/job.py', 'attack_batch'):
        "runs an attack run's agy inside a batch of the frame, with the frame's command first on agy's path",
    ('tools/gemini/job.py', 'remove_run_containers'):
        "removes the containers that carry the attack run's own label, a second removal beside the frame's",
    ('bench/tests/test_frame_table.py', 'test_a_folder_in_the_batchs_own_temporary_folder_may_be_named_on_a_call'):
        'the tests of the frame\'s table, whose commands reach a stand-in through the frame',
    ('bench/tests/test_frame_kinds.py', 'test_the_attack_batch_takes_the_jobs_tools_puts_its_command_first_and_ends_with_the_run'):
        "the frame's tests by kind, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_kinds.py', 'test_the_jobs_removal_records_its_fault_by_a_fixed_word_and_removes_nothing'):
        "the frame's tests by kind, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', '<top>'):
        "the frame's tests line by line: the stand-ins they write and the commands they give, which reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', '__init__'):
        "a stand-in container tool that answers what a test of the frame sets; starts nothing",
    ('bench/tests/test_frame_lines.py', 'test_a_batch_of_a_process_ends_it_at_a_request_to_end_unless_the_process_answers_that_itself'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_a_batch_whose_record_cannot_be_read_starts_stops_and_ends_by_what_it_holds_itself'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_a_batch_whose_record_says_it_stopped_starts_nothing'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_a_block_of_work_takes_the_batch_already_open_or_one_of_its_own_that_ends_with_it'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_a_call_of_the_frame_that_does_not_end_is_bounded_by_its_seconds_or_by_the_settings'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_a_command_of_no_words_is_refused_as_one_that_does_not_begin_with_the_tool'):
        "reads the words of a refusal that name the container tool; starts nothing",
    ('bench/tests/test_frame_lines.py', 'test_a_command_that_names_no_folder_does_not_read_the_allowed_folders'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_a_copy_names_one_container_of_the_batch_and_a_side_of_this_computer_in_the_allowed_folders'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_a_copy_to_or_from_the_root_is_refused_in_words_that_name_the_root'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_a_folder_in_the_batchs_own_temporary_folder_is_its_own_whatever_its_path_names'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_a_mark_is_read_only_from_an_answer_that_succeeded'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_a_question_asked_while_the_process_has_its_batch_goes_through_that_batch'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_a_question_takes_no_lock_and_opens_no_batch_unless_it_names_a_folder'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_a_record_lock_that_is_a_link_refuses_the_start_and_makes_nothing_where_it_points'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_a_socket_is_never_mounted_or_copied_but_may_lie_in_a_copied_folder'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_a_stop_whose_record_cannot_be_written_still_tells_and_collects'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_a_tool_that_is_not_a_program_is_not_there_and_a_call_of_it_gives_nothing'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_each_refusal_of_the_table_says_its_own_words'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_in_the_automatic_check_the_programs_container_command_refuses_every_call'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_space_is_given_back_only_on_this_computer_with_the_machine_running_and_no_container_running'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_space_is_not_given_back_without_an_answer_of_each_tool_and_a_trim_without_answer_is_said'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_the_allowed_folders_are_judged_once_for_a_command_and_on_every_command_that_names_one'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_the_command_on_the_path_is_refused_what_only_code_passes_and_names_its_caps'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_the_command_on_the_path_without_the_tool_at_its_place_says_there_is_no_batch_or_tool'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_the_frames_own_calls_give_the_tool_the_built_environment_and_nothing_of_the_callers'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_the_options_given_once_are_these_and_each_is_refused_twice'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_the_places_of_the_tools_are_these_for_each_platform'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_the_programs_of_a_batch_get_its_run_and_its_temporary_folder_and_the_command_only_when_it_has_one'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_the_questions_and_the_volumes_of_a_batch_pass_only_as_its_own'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_the_record_of_a_batch_is_written_once_whatever_becomes_of_its_folder'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_the_sensitive_names_and_the_names_never_on_the_way_are_these'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_what_the_table_has_is_read_into_this_structure'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_while_another_holds_the_record_past_its_bound_a_start_is_refused_and_a_stop_goes_on'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_lines.py', 'test_without_the_tool_at_its_place_a_command_is_refused_and_nothing_is_started'):
        "the frame's tests line by line, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_table.py', 'test_a_question_that_names_folders_of_the_container_machine_is_asked_in_a_batch'):
        "the tests of the frame's table, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_table.py', 'test_each_refusal_of_a_folder_of_the_container_machine_says_its_own_words'):
        "the tests of the frame's table, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_daemon.py', 'as_the_home_would_have_it'):
        "the tests that the tool reads none of the account's own settings: the real tool, through the one fixture that gives it, with a home folder of the test's own",
    ('bench/tests/test_frame_daemon.py', 'asked_of_the_frame'):
        "the tests that the tool reads none of the account's own settings: the real tool, through the one fixture that gives it, with a home folder of the test's own",
    ('bench/tests/test_frame_daemon.py', 'test_a_context_in_the_home_folder_that_names_another_daemon_does_not_move_the_frames_calls'):
        "the tests that the tool reads none of the account's own settings: the real tool, through the one fixture that gives it, with a home folder of the test's own",
    ('bench/tests/test_frame_daemon.py', 'test_a_plug_in_put_in_the_home_folder_is_not_run_by_the_frames_calls'):
        "the tests that the tool reads none of the account's own settings: the real tool, through the one fixture that gives it, with a home folder of the test's own",
    ('bench/tests/test_frame_reach.py', '<top>'):
        "the test of where tests reach the tools: its plug-in and its guarded test put refusing stand-ins in the frame's place and ask them",
    ('bench/tests/test_frame_reach.py', '_refused'):
        "reads, in the output of the suite run over test files made for the test, that the guard named the container tool's call; starts nothing",
    ('bench/tests/test_frame_reach.py', 'test_a_test_that_took_the_real_tools_and_gives_the_frame_a_stand_in_of_its_own_fails'):
        "reads, in the output of the suite run over a test file made for the test, that the guard named the container tool the test's fixture gave the frame; starts nothing",
    ('bench/tests/test_frame_reach.py', 'test_a_stand_in_of_a_fixture_of_the_file_still_standing_when_a_later_test_takes_the_real_tools_fails_that_test'):
        "reads, in the output of the suite run over a test file made for the test, that the guard named the container tool a fixture of the file gave the frame; starts nothing",
    ('bench/tests/test_frame_reach.py', 'test_a_test_that_takes_a_fixture_of_the_file_giving_its_own_tool_and_the_real_tools_fails_and_is_not_skipped'):
        "reads, in the output of the suite run over a test file made for the test, that the guard named the container tool a fixture of the file gave the frame; starts nothing",
    ('bench/tests/test_frame_reach.py', 'test_the_suite_fails_a_test_that_reaches_a_refused_tool_and_names_the_tool'):
        "the test of where tests reach the tools: its plug-in and its guarded test put refusing stand-ins in the frame's place and ask them",
    ('bench/tests/test_frame_slots.py', '<top>'):
        "the rows of the frame's table written out, which name the commands of the container tool",
    ('bench/tests/test_frame_slots.py', '__init__'):
        "the tests of the frame's table made from its rows, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_slots.py', 'container'):
        "the tests of the frame's table made from its rows, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_slots.py', 'counted_keywords'):
        "the tests of the frame's table made from its rows, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_slots.py', 'passes'):
        "the tests of the frame's table made from its rows, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_slots.py', 'test_a_caller_gives_the_start_of_the_tool_only_the_keywords_that_the_repositorys_callers_give'):
        "the tests of the frame's table made from its rows, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_slots.py', 'test_a_volume_from_what_a_folder_holds_is_written_as_the_folder_itself'):
        "the tests of the frame's table made from its rows, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_slots.py', 'test_a_volumes_source_and_a_copys_side_are_refused_by_the_reader_in_its_own_words'):
        "the tests of the frame's table made from its rows, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_slots.py', 'test_every_case_made_from_the_row_is_written_as_judged_and_reads_back_the_same'):
        "the tests of the frame's table made from its rows, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_slots.py', 'test_the_source_of_a_volume_is_one_of_three_kinds_by_one_rule'):
        "the tests of the frame's table made from its rows, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_slots.py', 'test_the_table_is_these_rows_written_out_and_an_option_taken_once_is_refused_twice'):
        "the tests of the frame's table made from its rows, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_slots.py', 'test_the_tool_reads_its_settings_from_a_folder_of_the_frames_own_and_talks_to_a_fixed_daemon'):
        "the tests of the frame's table made from its rows, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_slots.py', 'test_the_tool_starts_in_the_root_folder_whatever_folder_the_caller_is_in'):
        "the tests of the frame's table made from its rows, whose commands reach a stand-in through the frame",
    ('bench/tests/test_frame_slots.py', 'volume'):
        "the tests of the frame's table made from its rows, whose commands reach a stand-in through the frame",
}
