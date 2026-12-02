"""C1 — device runner dispatch + the shared result.json grading, exercised WITHOUT real hardware.
We assert the registry wiring, the profile→mode mapping, and executor._grade_result (the real
function the runners use) over canned result.json dicts, including the C/D build gate."""
from app import executor, skills


def test_all_modes_registered():
    for mode in ("P", "A", "C", "D"):
        assert mode in executor.DEVICE_RUNNERS and callable(executor.DEVICE_RUNNERS[mode])


def test_profiles_map_to_modes():
    assert skills.get("py").deploy_mode == "P"
    assert skills.get("gst-launch").deploy_mode == "A"
    assert skills.get("gst-c").deploy_mode == "C"
    assert skills.get("cpp").deploy_mode == "D"


def test_grade_playing_with_output():
    r = {"playing_reached": True, "output_file_size": 100, "failure_reason": None, "build_passed": "N/A"}
    assert executor._grade_result(r, needs_build=False) == ("pass", "pass")


def test_grade_not_playing():
    assert executor._grade_result({"playing_reached": False, "build_passed": "N/A"}, False) == ("fail", "skip")


def test_grade_playing_no_output():
    r = {"playing_reached": True, "output_file_size": 0, "failure_reason": None, "build_passed": "N/A"}
    assert executor._grade_result(r, False) == ("pass", "fail")


def test_grade_build_failed_blocks_cd():
    # even a fully-playing run fails if the C/D build didn't pass
    r = {"playing_reached": True, "output_file_size": 100, "failure_reason": None, "build_passed": False}
    assert executor._grade_result(r, needs_build=True) == ("fail", "skip")
    # P/A ('N/A') are unaffected by the build gate
    r2 = {**r, "build_passed": "N/A"}
    assert executor._grade_result(r2, needs_build=False) == ("pass", "pass")
