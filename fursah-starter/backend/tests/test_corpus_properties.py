"""Properties every shipped announcement must satisfy through preparation, grouping, the availability check and search."""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
import hashlib
import json
import math
import random
import re
import shutil

from fastapi.testclient import TestClient
import pytest

from app.availability import availability
from app.cards import collect_candidate_pools
from app.eligibility import evaluate
from app.text import normalize_text
from app.grouping import resolve_groups
from app.text import city_key
from app.infrastructure.config import get_settings
from app import main
from app.main import app
from app.schemas import DiscoveryResponse, OpportunityDetailsResponse
from search_helpers import search_opportunities
from conftest import DEFAULT_NOW, interpret_reading, make_opportunity, make_request
from model_fakes import asked_queries, fake_chat, reads_each_query_as_its_topic
from evals.raw_auditor import IndependentRawAuditor
from prepare.announcement_reading import FIELD_KEYS, reading_text
from prepare.build import prepare
from prepare.extraction import extract_announcement
from prepare.raw_csv import load_raw_with_fingerprint

NOW = DEFAULT_NOW
RIYADH = timezone(timedelta(hours=3))
OTHER_OFFSETS = (timezone.utc, timezone(timedelta(hours=-11)), timezone(timedelta(hours=14)))
SEED = 20261018
CATALOG = json.loads((get_settings().data_dir / "profile-options.json").read_text(encoding="utf-8"))
OPPORTUNITY_TYPES = {"workshop", "course", "internship", "competition", "volunteering", "event"}
DELIVERY_MODES = {"in_person", "online", "hybrid"}
REGISTRATION_STATUSES = {None, "open", "closed", "full", "cancelled", "paused", "not_open_yet"}
RECOMMENDABLE_STATUSES = {"open", "unknown"}
AVAILABILITY_STATUSES = RECOMMENDABLE_STATUSES | {"closed", "full", "cancelled", "paused", "not_open", "not_open_yet"}
TERMINAL_REASONS = {"deadline_passed", "ended", "started"}
AVAILABILITY_REASONS = TERMINAL_REASONS | {None, "registration_unavailable", "not_open"}
INTERNAL_NAME = re.compile(r"\b[a-z]+_[a-z_]+\b")
RAW_FLOAT = re.compile(r"\d\.0\b")


def _after_each_arabic_letter(text, mark):
    return "".join(char + mark if "ء" <= char <= "ي" else char for char in text)


def _word_final(text, old, new):
    return " ".join(word[:-1] + new if word.endswith(old) else word for word in text.split(" "))


NORMALISERS = {"normalize_text": normalize_text, "reading_text": reading_text}
SPELLING_VARIANTS = {
    "fatha": lambda text: _after_each_arabic_letter(text, "\u064e"),
    "shadda_kasra": lambda text: _after_each_arabic_letter(text, "\u0651\u0650"),
    "tatweel": lambda text: _after_each_arabic_letter(text, "\u0640"),
    "bare_alef": lambda text: text.translate(str.maketrans("أإآ", "ااا")),
    "alef_wasla": lambda text: text.replace("ا", "\u0671", 1),
    "alef_maqsura": lambda text: _word_final(text, "ي", "ى"),
    "final_haa": lambda text: _word_final(text, "ة", "ه"),
}
VARIANT_GAPS = {("normalize_text", "final_haa"), ("reading_text", "final_haa")}


def _known(finding):
    return pytest.mark.xfail(strict=True, raises=AssertionError, reason=finding)


def _spelling_case(name, variant):
    gap = (name, variant) in VARIANT_GAPS
    return pytest.param(name, variant, marks=[_known(f"P5: {name} keys the {variant} spelling apart")] if gap else [])


SPELLING_CASES = [_spelling_case(name, variant) for name in NORMALISERS for variant in SPELLING_VARIANTS]


@pytest.fixture(scope="module")
def settings():
    return get_settings()


@pytest.fixture(scope="module")
def rows(settings):
    return load_raw_with_fingerprint(settings.data_dir)[1]


@pytest.fixture(scope="module")
def announcements(rows):
    return [extract_announcement(row) for row in rows]


@pytest.fixture(scope="module")
def auditor(settings):
    return IndependentRawAuditor(settings.data_dir / "raw/raw_opportunities.csv")


@pytest.fixture(scope="module")
def groups(announcements):
    return resolve_groups(announcements, NOW)


@pytest.fixture(scope="module")
def groups_over_time(announcements):
    published = sorted(found.published_at for found in announcements)
    instants = {published[0], *random.Random(SEED).sample(published, 6), published[-1], NOW, NOW + timedelta(days=365)}
    return [(instant, resolve_groups(announcements, instant)) for instant in sorted(instants)]


@pytest.fixture(scope="module")
def corpus_strings(settings, announcements):
    catalog = CATALOG
    found = {text for key in ("CITIES", "MAJORS", "INTERESTS", "SKILLS") for text in catalog[key]}
    for announcement in announcements:
        fields = announcement.fields
        found.update(fields[key] for key in ("title", "city", "organizer", "required_major") if fields[key])
        found.update(fields["required_skills"] or [])
    return sorted(found)


@pytest.fixture(scope="module")
def api():
    deps = main
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(deps.settings, "evaluation_time", NOW)
        with TestClient(app) as client:
            yield client, deps.repository.snapshot(NOW).groups


def _sampled_form(rng, catalog):
    profile = {
        "city": rng.choice(catalog["CITIES"]),
        "education_level": rng.choice([value for value, _ in catalog["EDUCATION_OPTIONS"] if value]),
        "field_of_study": rng.choice(catalog["MAJORS"]),
        "skills": [{"name": name} for name in rng.sample(catalog["SKILLS"], rng.randint(0, 3))],
    }
    constraints = {
        "location_preference": rng.sample(catalog["CITIES"], rng.randint(1, 2)),
        "max_budget_sar": float(rng.choice([0, 50, 100, 500, 2000])),
        "delivery_modes": rng.sample(sorted(DELIVERY_MODES), rng.randint(1, 2)),
        "opportunity_types": rng.sample(sorted(OPPORTUNITY_TYPES), rng.randint(1, 2)),
        "max_duration_days": rng.choice([1, 3, 7, 30]),
    }
    return {
        "profile": {key: value for key, value in profile.items() if rng.random() < 0.5},
        "constraints": {key: value for key, value in constraints.items() if rng.random() < 0.35},
        "constraint_resolution": rng.choice([None, "query", "profile"]),
    }


@pytest.fixture(scope="module")
def replays(api, settings):
    rng, catalog = random.Random(SEED), CATALOG
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("app.llm.chat", fake_chat(reads_each_query_as_its_topic()))
        bodies = [
            {"query": q, **f}
            for q in asked_queries()
            for f in ({"profile": {}, "constraints": {}}, _sampled_form(rng, catalog))
        ]
        exchanges = [(body, api[0].post("/api/v1/discover", json=body)) for body in bodies]
    return exchanges


@pytest.fixture(scope="module")
def details_pages(api):
    client, snapshot = api
    return {oid: client.get(f"/api/v1/opportunities/{oid}") for oid in snapshot}


@pytest.fixture(scope="module")
def title_searches(groups):
    browse = make_request("فرص")
    eligible, _ = collect_candidate_pools(browse, interpret_reading(browse), groups, NOW)
    titles = sorted({item.group.fields["title"] for item in eligible})
    answers = {}
    for title in random.Random(SEED).sample(titles, 20):
        request = make_request(title)
        answers[title] = search_opportunities(
            request, interpret_reading(request, topic=title, search_terms=[title]), groups, NOW
        )
    return answers


@pytest.fixture(scope="module")
def user_facing_texts(replays, details_pages):
    texts = set()
    for _, response in replays:
        answer = response.json()
        texts.update([answer["message"], *answer["interpreted_filters"], *answer["missing_explanations"]])
        for card in answer["recommendations"]:
            texts.update([card["reason"], *card["caveats"], card["next_action"] or ""])
    for response in details_pages.values():
        texts.update(response.json()["data_warnings"])
    return sorted(texts)


def _card_problems(card, groups_by_id, auditor):
    group = groups_by_id.get(card.opportunity_id)
    if group is None:
        return ["unknown opportunity"]
    status, reason, _ = availability(group, NOW)
    checks = {
        "sources outside the group": not set(card.source_ids) <= set(group.source_ids),
        "unavailable": reason is not None or status not in RECOMMENDABLE_STATUSES,
        "fails the raw audit": not auditor.audit_group_sources(card.source_ids, NOW)[0],
        "status differs from the availability check": card.application_status != status,
        "evidence version differs from the group": card.evidence_version != group.evidence_version,
        "title differs from the group": card.title != group.fields["title"],
    }
    return [problem for problem, found in checks.items() if found]


def test_every_row_extracts_with_verbatim_evidence_and_matching_hash(rows, announcements):
    assert len(announcements) == len(rows) == 1000
    for row, found in zip(rows, announcements, strict=True):
        sid = row["source_id"]
        assert (found.source_id, found.content) == (sid, row["content"])
        assert set(found.fields) == set(FIELD_KEYS), sid
        assert set(found.evidence) <= set(FIELD_KEYS), sid
        assert all(excerpt in found.content for excerpt in found.evidence.values()), sid
        assert found.sha256 == hashlib.sha256(found.content.encode()).hexdigest(), sid


def test_prepare_reproduces_the_shipped_snapshot_byte_for_byte(settings, tmp_path):
    (tmp_path / "raw").mkdir()
    shutil.copy(settings.data_dir / "raw/raw_opportunities.csv", tmp_path / "raw")
    assert prepare(settings.model_copy(update={"data_dir": tmp_path})) == 1000
    rebuilt = (tmp_path / "prepared/opportunities.json").read_bytes()
    assert rebuilt == (settings.data_dir / "prepared/opportunities.json").read_bytes()


def test_extraction_is_repeatable_in_any_row_order(rows, announcements):
    first = {found.source_id: found for found in announcements}
    shuffled = random.Random(SEED).sample(rows, len(rows))
    assert [row["source_id"] for row in shuffled if extract_announcement(row) != first[row["source_id"]]] == []


def test_typed_fields_stay_within_their_domains(settings, announcements):
    cities = {city_key(city) for city in CATALOG["CITIES"]}
    for found in announcements:
        fields, sid = found.fields, found.source_id
        assert found.published_at.utcoffset() is not None, sid
        assert fields["title"].strip() and fields["title"] in found.content, sid
        assert fields["opportunity_type"] in OPPORTUNITY_TYPES, sid
        assert fields["delivery_mode"] in DELIVERY_MODES, sid
        assert fields["registration_status"] in REGISTRATION_STATUSES, sid
        assert fields["city"] is None or city_key(fields["city"]) in cities, sid
        fee, days = fields["fee_sar"], fields["duration_days"]
        assert fee is None or (math.isfinite(fee) and fee >= 0), sid
        assert days is None or days >= 1, sid
        start, end = fields["start_date"], fields["end_date"]
        assert start is None or end is None or start <= end, sid
        assert fields["deadline_instant"] is None or fields["deadline_instant"].utcoffset() is not None, sid


def test_groups_partition_the_visible_announcements_at_every_instant(announcements, groups_over_time):
    for instant, groups_then in groups_over_time:
        visible = sorted(found.source_id for found in announcements if found.published_at <= instant)
        assert sorted(sid for group in groups_then for sid in group.source_ids) == visible, instant
        assert all(group.source_ids for group in groups_then), instant
        assert len({group.opportunity_id for group in groups_then}) == len(groups_then), instant


def test_group_identity_is_stable_and_evidence_version_follows_membership(groups_over_time):
    earlier = {}
    for instant, groups_then in groups_over_time:
        current = {sid: group for group in groups_then for sid in group.source_ids}
        for sid, before in earlier.items():
            after = current[sid]
            assert after.opportunity_id == before.opportunity_id, (sid, instant)
            same_sources = after.source_ids == before.source_ids
            assert (after.evidence_version == before.evidence_version) == same_sources, (sid, instant)
        earlier = current


def test_availability_outcomes_are_known_offset_independent_and_never_reopen(groups):
    grid = [NOW + timedelta(days=day, hours=hour) for day in range(-50, 130, 2) for hour in (0, 21)]
    grid.append(NOW + timedelta(days=365))
    for group in groups:
        closed_since = None
        for index, instant in enumerate(grid):
            outcome = availability(group, instant)
            status, reason, _ = outcome
            context = (group.opportunity_id, instant, outcome)
            assert status in AVAILABILITY_STATUSES and reason in AVAILABILITY_REASONS, context
            assert reason is not None or status in RECOMMENDABLE_STATUSES, context
            assert availability(group, instant.astimezone(OTHER_OFFSETS[index % 3])) == outcome, context
            assert closed_since is None or reason is not None, (*context, closed_since)
            if reason in TERMINAL_REASONS and closed_since is None:
                closed_since = instant


def test_date_only_deadline_is_open_through_its_riyadh_day_and_closed_after(groups):
    checked = 0
    for group in groups:
        stated = group.conflict_values.get("deadline_date") or [group.fields.get("deadline_date")]
        if None in stated or group.fields.get("deadline_instant") or group.conflict_values.get("deadline_instant"):
            continue
        checked += 1
        last_minute = datetime.combine(max(stated), time(23, 59), RIYADH)
        for instant in (last_minute, last_minute.astimezone(timezone.utc)):
            assert availability(group, instant)[1] != "deadline_passed", (group.opportunity_id, instant)
        midnight = last_minute + timedelta(minutes=1)
        for instant in (midnight, midnight.astimezone(OTHER_OFFSETS[1])):
            assert availability(group, instant)[1] is not None, (group.opportunity_id, instant)
    assert checked > 0


@pytest.mark.parametrize("offset_hours", [-11, 0, 3, 14])
def test_exact_deadline_instant_closes_at_the_instant_whatever_its_offset(offset_hours):
    cutoff = datetime(2026, 10, 20, 9, 30, tzinfo=timezone(timedelta(hours=offset_hours)))
    group = make_opportunity(deadline_instant=cutoff)
    before = cutoff - timedelta(seconds=1)
    for instant in (before, before.astimezone(timezone.utc)):
        assert availability(group, instant) == ("open", None, None)
    for instant in (cutoff, cutoff.astimezone(RIYADH), cutoff + timedelta(days=1)):
        assert availability(group, instant) == ("closed", "deadline_passed", "deadline_instant")


def test_registration_is_not_reported_unopened_after_every_disputed_opening_date(groups):
    today = NOW.astimezone(RIYADH).date()
    unopened = []
    for group in groups:
        stated = group.conflict_values.get("registration_opens_date")
        if stated and max(stated) <= today and availability(group, NOW)[1] == "not_open":
            unopened.append(group.opportunity_id)
    assert unopened == []


def test_candidate_pools_are_disjoint_available_and_pass_the_raw_audit(groups, auditor):
    request = make_request("فرص")
    reading = interpret_reading(request)
    for group in groups:
        evaluate(group, request, reading, NOW)
    eligible_items, blocked_items = collect_candidate_pools(request, reading, groups, NOW)
    eligible = {item.group.opportunity_id for item in eligible_items}
    assert eligible and not eligible & {item.group.opportunity_id for item in blocked_items}
    for item in (*eligible_items, *blocked_items):
        assert availability(item.group, NOW)[1] is None, item.group.opportunity_id
        assert auditor.audit_group_sources(item.group.source_ids, NOW) == (True, []), item.group.opportunity_id


def test_discover_replay_returns_only_grounded_available_cards(api, replays, auditor):
    _, snapshot = api
    statuses = set()
    for body, response in replays:
        assert response.status_code == 200, body
        answer = DiscoveryResponse.model_validate(response.json())
        statuses.add(answer.status.value)
        allowed_counts = (1, 2, 3) if answer.status.value == "ok" else (0,)
        assert len(answer.recommendations) in allowed_counts, body
        for card in answer.recommendations:
            assert _card_problems(card, snapshot, auditor) == [], (body, card.opportunity_id)
    assert statuses == {"ok", "no_match", "needs_info"}


def test_details_of_every_group_agree_with_the_availability_check(api, groups, details_pages):
    _, snapshot = api
    prepared_afresh = {group.opportunity_id: group.evidence_version for group in groups}
    assert {oid: group.evidence_version for oid, group in snapshot.items()} == prepared_afresh
    for oid, response in details_pages.items():
        assert response.status_code == 200, oid
        page = OpportunityDetailsResponse.model_validate(response.json())
        group = snapshot[oid]
        assert (page.source_ids, page.evidence_version) == (group.source_ids, group.evidence_version), oid
        assert page.application_status == availability(group, NOW)[0], oid


def test_title_search_returns_only_grounded_available_cards(groups, title_searches, auditor):
    groups_by_id = {group.opportunity_id: group for group in groups}
    for title, answer in title_searches.items():
        assert answer.status.value == "ok" and 1 <= len(answer.recommendations) <= 3, title
        for card in answer.recommendations:
            assert _card_problems(card, groups_by_id, auditor) == [], (title, card.opportunity_id)


def test_searching_an_eligible_title_shows_the_opportunity_with_that_title(title_searches):
    shown = {
        title: {normalize_text(card.title) for card in answer.recommendations}
        for title, answer in title_searches.items()
    }
    assert [title for title, cards in shown.items() if normalize_text(title) not in cards] == []


def test_user_facing_text_names_no_internal_field_and_shows_no_raw_float(user_facing_texts):
    assert [text for text in user_facing_texts if INTERNAL_NAME.search(text) or RAW_FLOAT.search(text)] == []


@pytest.mark.parametrize(("name", "variant"), SPELLING_CASES)
def test_normalised_key_ignores_spelling_variants(corpus_strings, name, variant):
    normalise, respell = NORMALISERS[name], SPELLING_VARIANTS[variant]
    assert [text for text in corpus_strings if normalise(respell(text)) != normalise(text)] == []
