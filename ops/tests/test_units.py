"""Fast checks that need nothing running."""

import json
import re
from types import SimpleNamespace

import pytest

from searchops.agents.local_model import OneCallModel, plain_messages
from searchops.agents.team import StopAfterProposal, _diagnosis_from
from searchops.causes import BY_NAME, CAUSES, TEAMS
from searchops.control.fixes import FIXES, FixError, validate
from searchops.control.runbook import RUNBOOK
from searchops.data.generate import products
from searchops.evaluation.relevance import CLASSES, judged_queries, ndcg
from searchops.evaluation.score import interval, report
from searchops.mcp_servers import policy, text
from searchops.settings import REPO, settings

# --- Synthetic catalogue ------------------------------------------------------------------------


def test_the_same_seed_gives_the_same_catalogue():
    assert list(products(300, 7, 0)) == list(products(300, 7, 0))
    assert list(products(300, 7, 0)) != list(products(300, 8, 0))


def test_a_block_does_not_depend_on_the_total():
    assert list(products(10_050, 7, 0))[:20] == list(products(500_000, 7, 0))[:20]


# --- Relevance metric ---------------------------------------------------------------------------


def test_ndcg_rewards_good_results_near_the_top():
    assert ndcg([3] * 10) == 1.0
    assert ndcg([]) == 0.0
    assert ndcg([3, 0, 0]) > ndcg([0, 0, 3])
    assert ndcg([3] + [1] * 9, "brand") == 1.0


def test_every_kind_of_query_is_judged():
    queries = judged_queries()
    assert {q.kind for q in queries} == set(CLASSES)
    query = next(q for q in queries if q.kind == "attribute" and q.attribute == "color")
    assert query.grade({"product_type": query.product_type, "color": query.value}) == 3
    assert query.grade({"product_type": query.product_type, "color": "other"}) == 1
    assert query.grade({"product_type": "other", "color": query.value}) == 0


def test_unlisted_synonyms_stay_out_of_the_synonym_filter():
    """Otherwise the semantic queries would measure the filter and not the vectors."""
    rules = json.loads(settings().index_definition.read_text())["settings"]["analysis"]["filter"]["product_synonyms"][
        "synonyms"
    ]
    listed = {word.strip() for rule in rules for word in rule.split(",")}
    for query in judged_queries():
        name = query.text.split(" ", 1)[1] if " " in query.text else query.text
        if query.kind == "semantic":
            assert name not in listed, query.text
        if query.kind == "synonym":
            assert name in listed, query.text


# --- Permissions --------------------------------------------------------------------------------


def test_tokens_cannot_be_forged_or_swapped():
    token = policy.token_for("indexing")
    assert policy.agent_of(token) == "indexing"
    assert policy.agent_of(token.replace("indexing", "remediation")) is None
    assert policy.agent_of("nobody.abc") is None
    assert policy.agent_of("") is None


def test_only_the_remediation_agent_can_propose():
    assert [a for a in policy.ALLOWED if policy.may_call(a, "remediation", "propose_fix")] == ["remediation"]


def test_no_tool_applies_a_fix():
    names = {tool for servers in policy.ALLOWED.values() for tools in servers.values() for tool in tools}
    assert not [n for n in names if re.search("apply|approve|execute|undo|rollback", n)]


def test_specialists_see_only_their_own_area():
    assert not policy.may_call("data_quality", "pipeline", "pipeline_status")
    assert not policy.may_call("indexing", "catalogue", "supplier_changes")


# --- Fixes --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "steps",
    [
        [],
        None,
        "restart_service",
        [{"action": "drop_index", "params": {}}],
        [{"action": "restart_service", "params": {}}],
        [{"action": "lift_write_block", "params": {"index": "products"}}],
        [{"action": "lift_write_block", "params": {}}] * 4,
    ],
)
def test_proposals_outside_the_list_are_refused(steps):
    with pytest.raises(FixError):
        validate(steps)


def test_a_valid_proposal_passes():
    steps = [{"action": "restore_settings", "params": {"component": "relay"}}, {"action": "resync_products"}]
    assert validate(steps)[1] == {"action": "resync_products", "params": {}}


def test_every_cause_has_a_runbook_entry_that_names_real_fixes():
    assert set(RUNBOOK) == set(BY_NAME)
    for cause in CAUSES:
        words = set(re.findall(r"[a-z_]+", " ".join(RUNBOOK[cause.name])))
        assert words & set(FIXES), cause.name


# --- Evaluation ---------------------------------------------------------------------------------


def test_the_scored_set_is_balanced_and_separate_from_development():
    from searchops.evaluation.run import dev_cases, test_cases

    scored, dev = test_cases(), dev_cases()
    failures = [c for c in scored if c.cause != "no_fault"]
    assert len(failures) == 200 and len(scored) == 220
    counts = [sum(c.cause == cause.name for c in failures) for cause in CAUSES]
    assert max(counts) - min(counts) <= 1
    assert sum(c.mechanism == "B" for c in failures) in range(90, 111)
    assert not {c.mechanism for c in dev} & {"B"}
    assert not {c.seed for c in dev} & {c.seed for c in scored}


def test_a_symptom_never_names_the_cause():
    from searchops.evaluation.failures import SYMPTOMS, VAGUE

    for sentence in [VAGUE, *(t for texts in SYMPTOMS.values() for t in texts)]:
        for cause in CAUSES:
            assert cause.name not in sentence and cause.name.replace("_", " ") not in sentence.lower()


def test_every_cause_has_both_mechanisms():
    from searchops.evaluation import failures

    for cause in CAUSES:
        assert cause.team in TEAMS
        assert hasattr(failures, f"{cause.name}_a") and hasattr(failures, f"{cause.name}_b")


def test_default_settings_match_the_schema():
    defaults = json.loads((REPO / "ops/searchops/evaluation/default_config.json").read_text())
    schema = (REPO / "db/schema.sql").read_text()
    for key, value in defaults.items():
        found = re.search(rf"\('{key}',\s*'(.*?)', 'setup'\)", schema, re.DOTALL)
        assert json.loads(found.group(1)) == value


# --- What the agents read -----------------------------------------------------------------------


def test_normal_values_are_not_marked_and_unusual_ones_are():
    from searchops.mcp_servers import text

    status = {
        "1_catalogue": {"products_changed_recently": 141, "products_deleted_recently": 4},
        "2_outbox": {"rows_waiting": 0},
        "3_relay": {"responding": True, "published_upserts": 141, "published_deletes": 4, "errors": 0},
        "4_queue": {"events_waiting": 81},
        "5_indexer": {
            "responding": True,
            "received_upserts": 60,
            "received_deletes": 4,
            "written_upserts": 60,
            "written_deletes": 4,
            "skipped_because_index_has_newer_version": 5,
            "sent_to_dead_letters": 2,
            "retries": 0,
        },
    }
    marked = [line for line in text.pipeline(status).splitlines() if "!" in line]
    assert marked == ["4. ! queue: 81 events waiting for the indexer (normal 0)"]
    assert "does not respond" in text.pipeline(status | {"5_indexer": {"responding": False}})


def test_a_sale_is_not_marked_and_a_wrong_unit_is():
    from searchops.mcp_servers import text

    def feed(now):
        return text.suppliers(
            {
                "busiest": [
                    {
                        "supplier": "SUP-001",
                        "products_changed": 60,
                        "of_which_new": 0,
                        "median_price": {"before": 50.0, "now": now},
                        "products_with_empty_field": "none",
                        "products_that_changed_category": 0,
                        "titles_with_odd_characters": 0,
                    }
                ]
            }
        )

    assert "! median price" not in feed(38.0)
    assert "! median price" in feed(5000.0)
    assert "! median price" in feed(0.5)


# --- The adapter for small local models ---------------------------------------------------------


def _spec(name, **properties):
    return {
        "name": name,
        "description": f"{name} does something.",
        "inputSchema": {"json": {"type": "object", "properties": properties}},
    }


def _offered(messages, **budget):
    model = OneCallModel(
        report="Finding", client_args={"api_key": "x"}, model_id="m", params={"temperature": 0}, **budget
    )
    request = model.format_request(messages, [_spec("queue"), _spec("index"), _spec("Finding")], "You investigate.")
    schema = request["response_format"]["json_schema"]["schema"]
    return [option["properties"]["tool"]["const"] for option in schema["anyOf"]]


def _call(name, number):
    return [
        {"role": "assistant", "content": [{"toolUse": {"name": name, "toolUseId": str(number), "input": {}}}]},
        {"role": "user", "content": [{"toolResult": {"toolUseId": str(number), "content": [{"text": "12 waiting"}]}}]},
    ]


def test_a_tool_is_offered_once_and_the_report_only_after_enough_looks():
    start = [{"role": "user", "content": [{"text": "Incident: search is stale"}]}]
    assert _offered(start, at_least=1, at_most=2) == ["queue", "index"]
    assert _offered(start + _call("queue", 1), at_least=1, at_most=2) == ["index", "Finding"]
    assert _offered(start + _call("queue", 1) + _call("index", 2), at_least=1, at_most=2) == ["Finding"]


def test_the_report_can_be_limited_to_what_was_found():
    model = OneCallModel(
        report="Finding", choices=lambda: {"cause": ["relay_stopped"]}, client_args={"api_key": "x"}, model_id="m"
    )
    request = model.format_request([], [_spec("Finding", cause={"type": "string"})], "You decide.")
    fields = request["response_format"]["json_schema"]["schema"]["anyOf"][0]["properties"]["input"]["properties"]
    assert fields["cause"]["enum"] == ["relay_stopped"]


def test_tool_calls_and_results_become_plain_text():
    messages = plain_messages([{"role": "user", "content": [{"text": "Incident"}]}, *_call("queue", 1)])
    assert [m["role"] for m in messages] == ["user", "assistant", "user"]
    assert json.loads(messages[1]["content"]) == {"tool": "queue", "input": {}}
    assert messages[2]["content"] == "Result of queue:\n12 waiting"


# --- Scoring ------------------------------------------------------------------------------------


def test_wilson_interval_matches_known_values():
    low, high = interval(196, 200)
    assert (round(low, 3), round(high, 3)) == (0.950, 0.992)


def test_report_keeps_healthy_controls_out_of_the_accuracy():
    def row(cause, said, mechanism="A"):
        return {
            "who": "rules",
            "cause": cause,
            "mechanism": mechanism,
            "seconds": 1.0,
            "correct": cause == said,
            "diagnosis": {"root_cause": said},
        }

    summary = report(
        [row("relay_stopped", "relay_stopped"), row("garbled_text", "no_fault", "B"), row("no_fault", "no_fault", "-")]
    )
    assert "| Correct root cause | 1 of 2 (50.0%) |" in summary
    assert "| Healthy platform left alone | 1 of 1 (100.0%) |" in summary
    assert "- 1 x `garbled_text` (B) called `no_fault`" in summary


# --- What the agents read -----------------------------------------------------------------------


def _scores(**now):
    usual = {"overall": 0.86, "exact": 1.0, "attribute": 1.0, "brand": 0.9, "synonym": 1.0, "semantic": 0.13}
    return {kind: {"now": now.get(kind, value), "usual": value} for kind, value in usual.items()}


def test_a_drop_in_search_quality_is_marked_where_it_happened():
    healthy = {"word_only": _scores(), "vector_only": _scores(), "combined": _scores()}
    assert "!" not in text.relevance(healthy)
    assert text.relevance(healthy).endswith("all of this is normal.")
    lines = text.relevance(healthy | {"word_only": _scores(overall=0.75, synonym=0.1)}).splitlines()
    assert lines[0].startswith("! word-only search: worse than usual")
    assert lines[1].startswith("  kinds of query that fell: synonyms; as usual: exact names")
    assert [line for line in lines if line.startswith("!")] == lines[:1]


def test_a_setting_far_from_usual_comes_first():
    lines = text.settings(
        {"title_boost": {"now": 3.2, "usual": 3.0}, "vector_weight": {"now": 0.05, "usual": 0.5}}
    ).splitlines()
    assert lines == ["! vector_weight is 0.05, usually 0.5", "the other settings are normal: title_boost 3.2"]


def test_the_supervisor_can_only_name_a_cause_that_a_specialist_found():
    findings = []
    diagnosis = _diagnosis_from(findings)
    given = {"evidence": "99 rows wait in the outbox", "where": "relay"}
    findings.append("relay_stopped")
    assert diagnosis(root_cause="relay_stopped", **given).root_cause == "relay_stopped"
    assert diagnosis(root_cause="no_fault", **given)
    with pytest.raises(ValueError, match="They found: relay_stopped"):
        diagnosis(root_cause="indexer_stopped", **given)


@pytest.mark.parametrize(
    "answers, stops", [(["proposed. A person will decide."], 1), (["not proposed: search already matches"] * 9, 5)]
)
def test_the_remediation_agent_stops_with_or_without_a_proposal(answers, stops):
    hook, state = StopAfterProposal(5), {}
    for answer in answers:
        event = SimpleNamespace(
            tool_use={"name": "propose_fix"}, result={"content": [{"text": answer}]}, invocation_state=state
        )
        hook._check(event)
        if state.get("request_state", {}).get("stop_event_loop"):
            break
    assert hook.calls == stops
