from buff import macros, tuning


def test_describe_in_plain_words():
    assert macros.describe("A 60, wait 200, B+X 120, key:F5 50") == (
        "A (0.06 s) → wait 0.2 s → B + X (0.12 s) → F5 key (0.05 s)   ·   0.43 s in all")
    assert macros.describe("") == "Not set"
    assert macros.describe("A sixty").startswith("Not understood")


def test_text_round_trip():
    steps = [(frozenset({"X", "B"}), 123), (frozenset(), 2), (frozenset({"key:F5"}), 9000)]
    text = macros.to_text(steps)
    assert text == "B+X 120, wait 10, key:F5 5000"
    assert tuning.parse_macro(text) is not None


def test_recording_becomes_steps():
    A, B, X = "A", "B", "X"
    frames = [
        (0.0, frozenset()),           # nothing yet: ignored
        (1.00, frozenset({A})),       # A held 0.1 s
        (1.10, frozenset()),          # let go for 0.25 s
        (1.35, frozenset({B})),       # B alone for 8 ms: pressing B and X "together"
        (1.358, frozenset({B, X})),   # both for 0.2 s
        (1.558, frozenset({"PADDLE_L1"})),  # extras aren't recorded: same as nothing held
        (1.70, frozenset()),
    ]
    steps = macros.from_recording(frames, end=3.0)
    assert [(set(n), ms) for n, ms in steps] == [({A}, 100), (set(), 250), ({B, X}, 208)]
    assert tuning.parse_macro(macros.to_text(steps)) is not None
