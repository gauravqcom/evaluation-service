"""B2 (R3) — per-profile element extractors. The gst-launch case is the one that can't be a single
regex; these assert the real failure modes the grounding pass proved (first element, line
continuation, caps filters)."""
from app import skills


def test_python_extractor():
    src = 'p.add(Element("qtimlvconverter", "c"))\np.add(Element("filesrc", "src"))\n'
    assert set(skills.extract_python(src)) == {"qtimlvconverter", "filesrc"}


def test_cpp_extractor_decl_form():
    # C++ decl form has a var name before the paren — the python regex would miss it
    src = 'Element conv("qtimlvconverter", "c");\nElement dec("v4l2h264dec", "d");\n'
    assert set(skills.extract_cpp(src)) == {"qtimlvconverter", "v4l2h264dec"}


def test_gst_c_extractor():
    src = '  gst_element_factory_make ("filesrc", "src");\n  gst_element_factory_make("qtivoverlay","o");\n'
    assert set(skills.extract_gst_c(src)) == {"filesrc", "qtivoverlay"}


def test_gst_launch_first_element_and_continuation_and_caps():
    # first element has NO leading '!'; a '\'-newline continuation; a caps filter that must NOT
    # be captured as an element
    src = (
        "gst-launch-1.0 filesrc location=in.mp4 ! qtdemux ! \\\n"
        "  h264parse ! v4l2h264dec ! video/x-raw ! qtivoverlay ! \\\n"
        "  v4l2h264enc ! mp4mux ! filesink\n"
    )
    got = set(skills.extract_gst_launch(src))
    assert "filesrc" in got                 # first element captured
    assert "v4l2h264dec" in got             # survived the line continuation
    assert "qtivoverlay" in got
    assert "video" not in got               # caps filter 'video/x-raw' not treated as an element


def test_profiles_present():
    for k in ("py", "cpp", "gst-launch", "gst-c"):
        p = skills.get(k)
        assert callable(p.extractor)
        assert p.primary_entry == p.entry_files[0]
