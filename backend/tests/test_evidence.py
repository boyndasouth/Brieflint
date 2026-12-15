def test_ordered_fragments_d26():
    from brieflint.evidence import make_evidence_ordered, quote_fragments

    src = "one two three four five six seven. Eight nine ten eleven twelve thirteen fourteen."
    parts = quote_fragments(
        "one two three four five six … nine ten eleven twelve thirteen fourteen"
    )
    assert len(parts) == 2
    ev = make_evidence_ordered(parts, src, "u")
    assert ev.verified and ev.snippet == " … ".join(parts)
    assert not make_evidence_ordered(parts[::-1], src, "u").verified
    assert not make_evidence_ordered(["one two three", parts[1]], src, "u").verified
    assert quote_fragments("a . . . b") == ["a", "b"]
    assert quote_fragments("not “warranted by law ….” ... the court") == [
        "not “warranted by law",
        "the court",
    ]
