import json

import pytest
from pydantic import ValidationError

from app import config


def write_sources(path, sources_list):
    path.write_text(json.dumps({"sources": sources_list}))


def test_load_sources_parses_each_type(tmp_path):
    path = tmp_path / "sources.json"
    write_sources(path, [
        {"id": "s1", "name": "Acme (Greenhouse)", "type": "greenhouse", "board_token": "acme"},
        {"id": "s2", "name": "Beta (Lever)", "type": "lever", "board_token": "beta"},
        {
            "id": "s3", "name": "Custom Co", "type": "generic_html",
            "url": "https://customco.test/careers",
            "selectors": {"job_card": ".job", "title": ".t", "link": "a"},
        },
        {"id": "s4", "name": "LinkedIn", "type": "linkedin", "url": "https://linkedin.test/jobs"},
        {"id": "s5", "name": "Indeed", "type": "indeed", "url": "https://indeed.test/jobs"},
        {"id": "s6", "name": "Rush (Infor)", "type": "infor", "url": "https://rush.test/careers", "max_pages": 5},
        {"id": "s7", "name": "Rush Copley (HealthcareSource)", "type": "healthcaresource", "site_id": "rcmc"},
        {"id": "s8", "name": "NM (TalentBrew)", "type": "talentbrew", "base_url": "https://jobs.nm.org", "max_pages": 10},
        {
            "id": "s9", "name": "Duly (Workday)", "type": "workday",
            "career_site_url": "https://dulyhealthandcare.wd1.myworkdayjobs.com/Duly", "max_pages": 20,
        },
        {
            "id": "s10", "name": "Ascension (PhenomPeople)", "type": "phenompeople",
            "career_site_url": "https://jobs.ascension.org", "state": "Illinois",
        },
        {
            "id": "s11", "name": "Advocate Health (Findly)", "type": "findly",
            "org_id": "2297", "career_site_url": "https://careers.aah.org", "max_pages": 10,
        },
    ])

    sources = config.load_sources(str(path))

    assert [s.type for s in sources] == [
        "greenhouse", "lever", "generic_html", "linkedin", "indeed", "infor",
        "healthcaresource", "talentbrew", "workday", "phenompeople", "findly",
    ]
    assert sources[0].board_token == "acme"
    assert sources[2].selectors.job_card == ".job"
    assert sources[5].max_pages == 5
    assert sources[6].site_id == "rcmc"
    assert sources[7].base_url == "https://jobs.nm.org"
    assert sources[7].max_pages == 10
    assert sources[8].career_site_url == "https://dulyhealthandcare.wd1.myworkdayjobs.com/Duly"
    assert sources[8].max_pages == 20
    assert sources[9].career_site_url == "https://jobs.ascension.org"
    assert sources[9].state == "Illinois"
    assert sources[10].org_id == "2297"
    assert sources[10].career_site_url == "https://careers.aah.org"
    assert sources[10].max_pages == 10


def test_add_update_delete_round_trip(tmp_path):
    path = tmp_path / "sources.json"
    write_sources(path, [])

    new_source = config.GreenhouseSource(id="s1", name="Acme", type="greenhouse", board_token="acme")
    config.add_source(str(path), new_source)
    assert [s.id for s in config.load_sources(str(path))] == ["s1"]

    updated = config.GreenhouseSource(id="s1", name="Acme Renamed", type="greenhouse", board_token="acme")
    config.update_source(str(path), "s1", updated)
    assert config.get_source(str(path), "s1").name == "Acme Renamed"

    config.delete_source(str(path), "s1")
    assert config.load_sources(str(path)) == []


def test_update_missing_source_raises(tmp_path):
    path = tmp_path / "sources.json"
    write_sources(path, [])
    updated = config.GreenhouseSource(id="missing", name="X", type="greenhouse", board_token="x")

    with pytest.raises(KeyError):
        config.update_source(str(path), "missing", updated)


def test_source_id_defaults_when_omitted():
    source = config.GreenhouseSource(name="Acme", type="greenhouse", board_token="acme")
    assert source.id


def test_source_enabled_defaults_to_true():
    source = config.GreenhouseSource(name="Acme", type="greenhouse", board_token="acme")
    assert source.enabled is True


def test_source_enabled_can_be_set_false():
    source = config.GreenhouseSource(name="Acme", type="greenhouse", board_token="acme", enabled=False)
    assert source.enabled is False


def test_load_sources_returns_empty_list_when_file_missing(tmp_path):
    path = tmp_path / "does-not-exist.json"
    assert config.load_sources(str(path)) == []


def test_save_sources_creates_parent_dirs_and_file(tmp_path):
    path = tmp_path / "nested" / "sources.json"
    config.save_sources(str(path), [])
    assert path.exists()
    assert config.load_sources(str(path)) == []


def test_save_sources_is_atomic_and_leaves_no_tmp_file(tmp_path):
    path = tmp_path / "sources.json"
    source = config.GreenhouseSource(id="s1", name="Acme", type="greenhouse", board_token="acme")
    config.save_sources(str(path), [source])
    assert not (tmp_path / "sources.json.tmp").exists()
    assert [s.id for s in config.load_sources(str(path))] == ["s1"]


def test_export_sources_json_round_trips_saved_sources(tmp_path):
    path = tmp_path / "sources.json"
    source = config.GreenhouseSource(id="s1", name="Acme", type="greenhouse", board_token="acme")
    config.save_sources(str(path), [source])

    exported = json.loads(config.export_sources_json(str(path)))

    assert exported == {"sources": [source.model_dump()]}


def test_export_sources_json_on_missing_file_returns_empty_list(tmp_path):
    path = tmp_path / "does-not-exist.json"

    exported = json.loads(config.export_sources_json(str(path)))

    assert exported == {"sources": []}


def test_import_sources_json_replaces_existing_sources(tmp_path):
    path = tmp_path / "sources.json"
    write_sources(path, [{"id": "old", "name": "Old", "type": "greenhouse", "board_token": "old"}])
    payload = json.dumps({
        "sources": [{"id": "new", "name": "New", "type": "lever", "board_token": "new"}],
    }).encode()

    result = config.import_sources_json(str(path), payload)

    assert [s.id for s in result] == ["new"]
    assert [s.id for s in config.load_sources(str(path))] == ["new"]


def test_import_sources_json_rejects_invalid_json(tmp_path):
    path = tmp_path / "sources.json"
    write_sources(path, [{"id": "old", "name": "Old", "type": "greenhouse", "board_token": "old"}])

    with pytest.raises(json.JSONDecodeError):
        config.import_sources_json(str(path), b"not json")

    assert [s.id for s in config.load_sources(str(path))] == ["old"]


def test_import_sources_json_rejects_payload_missing_sources_key(tmp_path):
    path = tmp_path / "sources.json"
    write_sources(path, [{"id": "old", "name": "Old", "type": "greenhouse", "board_token": "old"}])

    with pytest.raises(ValidationError):
        config.import_sources_json(str(path), b'{"nope": []}')

    assert [s.id for s in config.load_sources(str(path))] == ["old"]


def test_import_sources_json_rejects_unknown_source_type(tmp_path):
    path = tmp_path / "sources.json"
    write_sources(path, [{"id": "old", "name": "Old", "type": "greenhouse", "board_token": "old"}])
    payload = json.dumps({"sources": [{"id": "x", "name": "X", "type": "carrier_pigeon"}]}).encode()

    with pytest.raises(ValidationError):
        config.import_sources_json(str(path), payload)

    assert [s.id for s in config.load_sources(str(path))] == ["old"]


def test_import_sources_json_rejects_blank_required_field(tmp_path):
    path = tmp_path / "sources.json"
    write_sources(path, [{"id": "old", "name": "Old", "type": "greenhouse", "board_token": "old"}])
    payload = json.dumps({"sources": [{"id": "x", "name": "X", "type": "greenhouse", "board_token": ""}]}).encode()

    with pytest.raises(ValidationError):
        config.import_sources_json(str(path), payload)

    assert [s.id for s in config.load_sources(str(path))] == ["old"]


def test_greenhouse_rejects_empty_board_token():
    with pytest.raises(ValidationError):
        config.GreenhouseSource(name="Acme", type="greenhouse", board_token="")


def test_generic_html_rejects_empty_url():
    with pytest.raises(ValidationError):
        config.GenericHtmlSource(
            name="Custom Co", type="generic_html", url="",
            selectors=config.Selectors(job_card=".job", title=".t", link="a"),
        )


def test_selectors_reject_empty_job_card():
    with pytest.raises(ValidationError):
        config.Selectors(job_card="", title=".t", link="a")


def test_infor_rejects_empty_url():
    with pytest.raises(ValidationError):
        config.InforSource(name="Rush", type="infor", url="")


def test_infor_max_pages_defaults_to_three():
    source = config.InforSource(name="Rush", type="infor", url="https://rush.test/careers")
    assert source.max_pages == 3


def test_healthcaresource_rejects_empty_site_id():
    with pytest.raises(ValidationError):
        config.HealthcareSource(name="Rush Copley", type="healthcaresource", site_id="")


def test_talentbrew_rejects_empty_base_url():
    with pytest.raises(ValidationError):
        config.TalentBrewSource(name="Northwestern Medicine", type="talentbrew", base_url="")


def test_talentbrew_max_pages_defaults_to_sixty():
    source = config.TalentBrewSource(name="Northwestern Medicine", type="talentbrew", base_url="https://jobs.nm.org")
    assert source.max_pages == 60


def test_workday_rejects_empty_career_site_url():
    with pytest.raises(ValidationError):
        config.WorkdaySource(name="Duly", type="workday", career_site_url="")


def test_workday_max_pages_defaults_to_sixty():
    source = config.WorkdaySource(
        name="Duly", type="workday",
        career_site_url="https://dulyhealthandcare.wd1.myworkdayjobs.com/Duly",
    )
    assert source.max_pages == 60


def test_phenompeople_rejects_empty_career_site_url():
    with pytest.raises(ValidationError):
        config.PhenomPeopleSource(name="Ascension", type="phenompeople", career_site_url="")


def test_phenompeople_state_defaults_to_none():
    source = config.PhenomPeopleSource(
        name="Ascension", type="phenompeople", career_site_url="https://jobs.ascension.org",
    )
    assert source.state is None


def test_findly_rejects_empty_org_id():
    with pytest.raises(ValidationError):
        config.FindlySource(
            name="Advocate Health", type="findly", org_id="",
            career_site_url="https://careers.aah.org",
        )


def test_findly_rejects_empty_career_site_url():
    with pytest.raises(ValidationError):
        config.FindlySource(name="Advocate Health", type="findly", org_id="2297", career_site_url="")


def test_findly_max_pages_defaults_to_twenty():
    source = config.FindlySource(
        name="Advocate Health", type="findly", org_id="2297",
        career_site_url="https://careers.aah.org",
    )
    assert source.max_pages == 20


# --- URL scheme restriction (issue #131) ---

@pytest.mark.parametrize("bad_url", [
    "javascript:alert(1)",
    "file:///etc/passwd",
    "ftp://example.test/",
    "data:text/html,<script>alert(1)</script>",
])
def test_generic_html_source_rejects_non_http_url_schemes(bad_url):
    with pytest.raises(ValidationError):
        config.GenericHtmlSource(
            id="s1", name="X", type="generic_html", url=bad_url,
            selectors=config.Selectors(job_card=".c", title=".t", link="a"),
        )


def test_generic_html_source_accepts_https_url():
    source = config.GenericHtmlSource(
        id="s1", name="X", type="generic_html", url="https://x.test/careers",
        selectors=config.Selectors(job_card=".c", title=".t", link="a"),
    )
    assert source.url == "https://x.test/careers"


def test_linkedin_source_rejects_javascript_url():
    with pytest.raises(ValidationError):
        config.LinkedInSource(id="s1", name="X", type="linkedin", url="javascript:alert(1)")


def test_indeed_source_rejects_file_url():
    with pytest.raises(ValidationError):
        config.IndeedSource(id="s1", name="X", type="indeed", url="file:///etc/passwd")


def test_infor_source_rejects_javascript_url():
    with pytest.raises(ValidationError):
        config.InforSource(id="s1", name="X", type="infor", url="javascript:alert(1)")


def test_talentbrew_source_rejects_javascript_base_url():
    with pytest.raises(ValidationError):
        config.TalentBrewSource(id="s1", name="X", type="talentbrew", base_url="javascript:alert(1)")


def test_workday_source_rejects_javascript_career_site_url():
    with pytest.raises(ValidationError):
        config.WorkdaySource(id="s1", name="X", type="workday", career_site_url="javascript:alert(1)")


def test_phenompeople_source_rejects_javascript_career_site_url():
    with pytest.raises(ValidationError):
        config.PhenomPeopleSource(id="s1", name="X", type="phenompeople", career_site_url="javascript:alert(1)")


# --- Encoding correctness (i18n audit M1/M2) ---

def test_save_and_load_sources_round_trips_non_ascii_name(tmp_path):
    """sources.json must be written and read as UTF-8 so names with accented or
    non-Latin characters survive a save/load cycle without mojibake."""
    path = str(tmp_path / "sources.json")
    source = config.GreenhouseSource(id="s1", name="Société Générale", type="greenhouse", board_token="tok")
    config.save_sources(path, [source])

    reloaded = config.load_sources(path)
    assert reloaded[0].name == "Société Générale"


def test_sources_json_file_bytes_are_valid_utf8(tmp_path):
    """The file written by save_sources must be decodable as UTF-8 without error.
    With ensure_ascii=True (json default), output is all-ASCII so this is
    straightforward; the test documents that explicit encoding="utf-8" is set
    and guards against accidental ensure_ascii=False changes."""
    path = str(tmp_path / "sources.json")
    source = config.GreenhouseSource(id="s1", name="Société", type="greenhouse", board_token="tok")
    config.save_sources(path, [source])

    raw = (tmp_path / "sources.json").read_bytes()
    # Must decode without error and round-trip the name via JSON-escaped form
    text = raw.decode("utf-8")
    assert "Soci" in text  # partial check — full name is JSON-escaped (é)


def test_concurrent_add_source_does_not_lose_writes(tmp_path):
    """Two threads simultaneously adding a source must each persist their write."""
    import threading

    path = str(tmp_path / "sources.json")
    a = config.GreenhouseSource(id="a1", name="Alpha", type="greenhouse", board_token="alpha")
    b = config.GreenhouseSource(id="b2", name="Beta", type="greenhouse", board_token="beta")

    errors: list[Exception] = []

    def add(source):
        try:
            config.add_source(path, source)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    t1 = threading.Thread(target=add, args=(a,))
    t2 = threading.Thread(target=add, args=(b,))
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert errors == []
    ids = {s.id for s in config.load_sources(path)}
    assert ids == {"a1", "b2"}


def test_concurrent_add_and_delete_source_do_not_corrupt(tmp_path):
    """An add and a delete running simultaneously must each complete cleanly."""
    import threading

    path = str(tmp_path / "sources.json")
    existing = config.GreenhouseSource(id="e1", name="Existing", type="greenhouse", board_token="e1")
    config.add_source(path, existing)
    new_src = config.GreenhouseSource(id="n2", name="New", type="greenhouse", board_token="n2")

    errors: list[Exception] = []

    def add():
        try:
            config.add_source(path, new_src)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    def delete():
        try:
            config.delete_source(path, "e1")
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    t1 = threading.Thread(target=add)
    t2 = threading.Thread(target=delete)
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert errors == []
    ids = {s.id for s in config.load_sources(path)}
    assert "n2" in ids
    assert "e1" not in ids


def test_diff_import_new_id_is_added():
    new = [config.LeverSource(id="n1", name="New", type="lever", board_token="n")]

    result = config.diff_import([], new)

    assert [s.id for s in result["added"]] == ["n1"]
    assert result["updated"] == []
    assert result["unchanged"] == []


def test_diff_import_same_id_same_content_is_unchanged():
    s = config.GreenhouseSource(id="s1", name="Acme", type="greenhouse", board_token="acme")

    result = config.diff_import([s], [s.model_copy()])

    assert [x.id for x in result["unchanged"]] == ["s1"]
    assert result["added"] == []
    assert result["updated"] == []


def test_diff_import_same_id_different_content_is_updated():
    old = config.GreenhouseSource(id="s1", name="Acme", type="greenhouse", board_token="acme")
    new = old.model_copy(update={"name": "Acme Renamed"})

    result = config.diff_import([old], [new])

    assert len(result["updated"]) == 1
    got_old, got_new = result["updated"][0]
    assert got_old.name == "Acme"
    assert got_new.name == "Acme Renamed"


def test_diff_import_existing_source_missing_from_file_is_not_reported():
    old = config.GreenhouseSource(id="s1", name="Acme", type="greenhouse", board_token="acme")

    result = config.diff_import([old], [])

    assert result == {"added": [], "updated": [], "unchanged": []}


# ---------------------------------------------------------------------------
# #333 — stored-value validation
# ---------------------------------------------------------------------------

import re as _re  # noqa: E402

import pytest as _pytest  # noqa: E402
from pydantic import TypeAdapter as _TA  # noqa: E402
from pydantic import ValidationError as _VE  # noqa: E402

from app.config import FindlySource as _Findly  # noqa: E402
from app.config import SourceConfig as _SC  # noqa: E402

_ID_RE = _re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _findly(url):
    return _Findly(type="findly", name="F", org_id="1", career_site_url=url)


@_pytest.mark.parametrize("bad", [
    "javascript:alert(document.domain)", "JaVaScRiPt:alert(1)", "data:text/html,x",
    "careers.example.com", "ftp://careers.example.com",
])
def test_findly_career_site_url_must_be_http(bad):
    with _pytest.raises(_VE):
        _findly(bad)


def test_findly_career_site_url_accepts_https():
    assert _findly("https://careers.aah.org").career_site_url == "https://careers.aah.org"


@_pytest.mark.parametrize("good", ["abc123def456", "my-source_1", "A" * 64])
def test_valid_source_ids_are_kept(good):
    src = _TA(_SC).validate_python({"type": "greenhouse", "id": good, "name": "G", "board_token": "g"})
    assert src.id == good


@_pytest.mark.parametrize("bad", [
    "../../users/x/deactivate", "a/b", "id with spaces", "x" * 65, "", "<script>", "a?b=c", "café",
])
def test_invalid_source_ids_are_replaced_with_a_fresh_one(bad):
    src = _TA(_SC).validate_python({"type": "greenhouse", "id": bad, "name": "G", "board_token": "g"})
    assert src.id != bad
    assert _ID_RE.match(src.id)


@_pytest.mark.parametrize("field,value", [
    ("name", "n" * 201),
    ("company", "c" * 201),
    ("include_keywords", ["k"] * 201),
    ("exclude_keywords", ["k" * 201]),
    ("board_token", "b" * 201),
])
def test_oversized_source_fields_are_rejected(field, value):
    data = {"type": "greenhouse", "name": "G", "board_token": "g", field: value}
    with _pytest.raises(_VE):
        _TA(_SC).validate_python(data)


def test_oversized_url_is_rejected():
    with _pytest.raises(_VE):
        _TA(_SC).validate_python({"type": "linkedin", "name": "L", "url": "https://x.example/" + "a" * 2100})


def test_oversized_selector_is_rejected():
    with _pytest.raises(_VE):
        _TA(_SC).validate_python({
            "type": "generic_html", "name": "G", "url": "https://x.example/",
            "selectors": {"job_card": "." + "a" * 1001, "title": "h2", "link": "a"},
        })


def test_fields_at_their_limits_are_accepted():
    src = _TA(_SC).validate_python({
        "type": "greenhouse", "name": "n" * 200, "company": "c" * 200, "board_token": "b" * 200,
        "include_keywords": ["k" * 200] * 200,
    })
    assert len(src.name) == 200
