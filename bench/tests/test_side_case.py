import os


def test_side_branch_failure_among_the_rest():
    assert os.environ.get("DODAM_SIDE_CASE") != "rest", "a case of a side branch: a test among the other tests fails"
