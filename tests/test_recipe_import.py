from datetime import datetime, timezone

import pytest

import recipe_import
from errors import INVALID, NOT_FOUND, RuleError

PAGE = "  Spicy salmon bowl\r\n\n\tServes 2  \n\n- 200 g salmon\n- rice   \n"


def test_a_pasted_page_is_kept_exactly_as_pasted_and_waits(conn):
    created = recipe_import.create(conn, {"text": PAGE, "link": "example.com/bowl"}, person="her")

    assert recipe_import.list_all(conn) == [created]
    assert created["status"] == "waiting"
    assert created["person"] == "her"
    assert created["label"] == "Spicy salmon bowl"
    assert recipe_import.text(conn, created["id"]) == PAGE


@pytest.mark.parametrize("text", ["", "   \n\t ", None, 42])
def test_a_blank_paste_is_refused(conn, text):
    with pytest.raises(RuleError) as refused:
        recipe_import.create(conn, {"text": text}, person="me")

    assert refused.value.kind == INVALID
    assert recipe_import.list_all(conn) == []


def test_a_paste_over_the_limit_is_refused_and_one_at_the_limit_is_kept(conn):
    recipe_import.create(conn, {"text": "x" * 200_000}, person="me")

    with pytest.raises(RuleError, match="200"):
        recipe_import.create(conn, {"text": "x" * 200_001}, person="me")
    assert len(recipe_import.list_all(conn)) == 1


# ---- Reading an import with the AI (run_waiting, with a fake AI) ------------

import recipes  # noqa: E402
from ai_service import AIError  # noqa: E402

BOWL = {
    "kind": "recipe",
    "name": "Spicy salmon bowl",
    "notes": "Cook the rice.",
    "categories": ["Poke bowl"],
    "components": [{"name": "Salmon", "quantity": 200, "unit": "g"}],
}


class FakeAI:
    """Answers each Run with the next scripted answer: an output, or an AIError to raise."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.runs = []

    def run(self, prompt, data, output_contract):
        self.runs.append({"prompt": prompt, "data": data, "output_contract": output_contract})
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer


class Waits:
    """A fake sleep: records how long it was asked to wait, waits for nothing."""

    def __init__(self):
        self.seconds = []

    def __call__(self, seconds):
        self.seconds.append(seconds)


def status(conn, import_id):
    return next(i for i in recipe_import.list_all(conn) if i["id"] == import_id)


def test_a_waiting_import_is_read_with_the_catalog_and_becomes_ready(conn, category, ingredient):
    ingredient("Ceapă")
    recipes.create(conn, {"name": "Spicy mayo", "category_ids": [category("Sauce")]})  # listed on Poke
    recipes.create(conn, {"name": "Lentil soup", "category_ids": [category("Soup")]})  # not listed
    waiting = recipe_import.create(conn, {"text": PAGE}, person="me")
    ai = FakeAI(BOWL)

    recipe_import.run_waiting(conn, ai, Waits())

    assert status(conn, waiting["id"])["status"] == "ready"
    [run] = ai.runs
    assert run["data"].endswith(PAGE)  # the paste reaches the AI exactly as pasted
    catalog = run["data"][: -len(PAGE)]
    assert "Ceapă" in catalog and "Spicy mayo" in catalog and "Poke bowl" in catalog
    assert "Lentil soup" not in catalog
    assert run["output_contract"]["type"] == "json_schema"


def test_a_page_that_isnt_a_recipe_fails_and_says_so(conn):
    waiting = recipe_import.create(conn, {"text": "Cookie settings"}, person="me")

    recipe_import.run_waiting(conn, FakeAI({"kind": "not_a_recipe"}), Waits())

    failed = status(conn, waiting["id"])
    assert failed["status"] == "failed"
    assert failed["error"] == "That page doesn't look like a recipe."


NOW = datetime(2026, 11, 14, 15, 0, tzinfo=timezone.utc)


def busy(retry_after=None):
    return AIError("transient", "service_busy", retry_after, run_id="r_busy")


def test_a_busy_service_is_waited_for_as_it_says_then_the_import_is_read(conn):
    waiting = recipe_import.create(conn, {"text": PAGE}, person="me")
    waits = Waits()

    recipe_import.run_waiting(conn, FakeAI(busy("2026-11-14T15:00:05Z"), BOWL), waits, now=lambda: NOW)

    assert waits.seconds == [5]
    assert status(conn, waiting["id"])["status"] == "ready"


def test_an_unreachable_service_is_retried_with_longer_waits_then_the_import_fails(conn):
    waiting = recipe_import.create(conn, {"text": PAGE}, person="me")
    waits = Waits()
    unreachable = [AIError("transient", "connection") for _ in range(5)]

    recipe_import.run_waiting(conn, FakeAI(*unreachable), waits, now=lambda: NOW)

    assert waits.seconds == [30, 120, 600, 600]  # 5 attempts
    failed = status(conn, waiting["id"])
    assert failed["status"] == "failed"
    assert failed["error"] == "The AI service couldn't be reached. Try again later."


def test_a_reached_usage_limit_is_waited_out_until_it_resets(conn):
    waiting = recipe_import.create(conn, {"text": PAGE}, person="me")
    waits = Waits()
    limit = AIError("claude_account", "usage_limit_reached", "2026-11-14T17:30:00Z", run_id="r_limit")

    recipe_import.run_waiting(conn, FakeAI(*[limit] * 6, BOWL), waits, now=lambda: NOW)

    assert waits.seconds == [9000] * 6  # 2 h 30 min each; never runs out of attempts
    assert status(conn, waiting["id"])["status"] == "ready"


@pytest.mark.parametrize(
    "err, message",
    [
        (
            AIError("claude_account", "usage_limit_reached", None, run_id="r_7"),
            "The Claude token needs attention: renew it, or wait for its usage limit to reset.",
        ),
        (
            AIError("claude_account", "claude_token_rejected", None, run_id="r_7"),
            "The Claude token needs attention: renew it, or wait for its usage limit to reset.",
        ),
        (AIError("request", "claude_refused", None, run_id="r_7"), "Couldn't read a recipe from that page."),
        (AIError("request", "output_contract_not_met", None, run_id="r_7"), "Couldn't read a recipe from that page."),
        (AIError("client", "invalid_client_key", None, run_id="r_7"), "Something broke in the AI service. (run r_7)"),
        (AIError("service", "internal_error", None, run_id="r_7"), "Something broke in the AI service. (run r_7)"),
    ],
)
def test_a_failure_nobody_can_wait_out_fails_at_once_and_keeps_its_run_id(conn, err, message):
    waiting = recipe_import.create(conn, {"text": PAGE}, person="me")
    waits = Waits()

    recipe_import.run_waiting(conn, FakeAI(err), waits, now=lambda: NOW)

    failed = status(conn, waiting["id"])
    assert (failed["status"], failed["error"], failed["run_id"]) == ("failed", message, "r_7")
    assert waits.seconds == []


class During(FakeAI):
    """A FakeAI that does something else while its Run is going on."""

    def __init__(self, meanwhile, *answers):
        super().__init__(*answers)
        self.meanwhile = meanwhile

    def run(self, prompt, data, output_contract):
        self.meanwhile()
        return super().run(prompt, data, output_contract)


def test_a_second_thread_reads_nothing_while_an_import_is_being_read_and_the_first_reads_both(conn):
    first = recipe_import.create(conn, {"text": "First page"}, person="me")
    second = recipe_import.create(conn, {"text": "Second page"}, person="her")
    other_thread = FakeAI()  # gunicorn's other process, started by the second Import
    first_thread = During(lambda: recipe_import.run_waiting(conn, other_thread, Waits()), BOWL, BOWL)

    recipe_import.run_waiting(conn, first_thread, Waits())

    assert other_thread.runs == []  # never two Runs at once
    assert [r["data"].endswith(p) for r, p in zip(first_thread.runs, ("First page", "Second page"))] == [True, True]
    assert [status(conn, i["id"])["status"] for i in (first, second)] == ["ready", "ready"]


def test_an_import_deleted_while_being_read_stays_deleted(conn):
    doomed = recipe_import.create(conn, {"text": PAGE}, person="me")

    recipe_import.run_waiting(conn, During(lambda: recipe_import.delete(conn, doomed["id"]), BOWL), Waits())

    assert recipe_import.list_all(conn) == []


class Killed(BaseException):
    """The app stopping mid-Run (a deploy, a restart): nothing gets to clean up."""


def test_an_import_cut_off_by_a_restart_waits_again(conn):
    cut_off = recipe_import.create(conn, {"text": PAGE}, person="me")
    with pytest.raises(Killed):
        recipe_import.run_waiting(conn, FakeAI(Killed()), Waits())
    assert status(conn, cut_off["id"])["status"] == "reading"

    recipe_import.recover(conn)

    assert status(conn, cut_off["id"])["status"] == "waiting"


def test_a_bug_while_reading_fails_that_import_and_the_next_is_still_read(conn):
    broken = recipe_import.create(conn, {"text": "First page"}, person="me")
    fine = recipe_import.create(conn, {"text": "Second page"}, person="me")

    recipe_import.run_waiting(conn, FakeAI(KeyError("kind"), BOWL), Waits())

    assert status(conn, broken["id"])["error"] == "Something broke in the AI service."
    assert status(conn, fine["id"])["status"] == "ready"


def test_a_failed_import_can_be_retried_and_then_read(conn):
    failed = recipe_import.create(conn, {"text": PAGE}, person="me")
    recipe_import.run_waiting(conn, FakeAI(AIError("service", "internal_error", run_id="r_1")), Waits())

    retried = recipe_import.retry(conn, failed["id"])

    assert (retried["status"], retried["error"]) == ("waiting", None)
    recipe_import.run_waiting(conn, FakeAI(BOWL), Waits())
    assert status(conn, failed["id"])["status"] == "ready"


def test_only_a_failed_import_can_be_retried(conn):
    waiting = recipe_import.create(conn, {"text": PAGE}, person="me")

    with pytest.raises(RuleError) as refused:
        recipe_import.retry(conn, waiting["id"])
    assert refused.value.kind == INVALID
    with pytest.raises(RuleError) as missing:
        recipe_import.retry(conn, 999)
    assert missing.value.kind == NOT_FOUND


# ---- The Draft of a ready import --------------------------------------------


def ready(conn, output, link=None):
    created = recipe_import.create(conn, {"text": PAGE, "link": link}, person="me")
    recipe_import.run_waiting(conn, FakeAI(output), Waits())
    return created["id"]


def test_a_ready_import_opens_as_a_draft_matched_to_the_catalog_by_same_name(conn, category, ingredient):
    ceapa = ingredient("Ceapă")
    mayo = recipes.create(conn, {"name": "Spicy mayo", "category_ids": [category("Sauce")]})
    import_id = ready(
        conn,
        {
            "kind": "recipe",
            "name": "Spicy salmon bowl",
            "notes": "Cook the rice.\nAs written: salt to taste",
            "categories": ["poke BOWL", "Dessert"],
            "components": [
                {"name": "ceapa", "quantity": 1, "unit": "pcs"},
                {"name": "spicy  mayo", "quantity": 2, "unit": "tbsp"},
                {"name": "Salt", "quantity": 0, "unit": "pinch"},
            ],
        },
        link="example.com/bowl",
    )
    ingredient("Salt")  # added after the AI answered: still reused

    draft = recipe_import.draft(conn, import_id)

    assert draft == {
        "import_id": import_id,
        "name": "Spicy salmon bowl",
        "url": "example.com/bowl",
        "notes": "Cook the rice.\nAs written: salt to taste",
        "category_ids": [category("Poke bowl")],
        "components": [
            {"type": "ingredient", "id": ceapa, "name": "Ceapă", "quantity": 1, "unit": "pcs"},
            {"type": "recipe", "id": mayo["id"], "name": "Spicy mayo", "quantity": 2, "unit": "tbsp"},
            {"type": "ingredient", "id": conn.execute("SELECT id FROM ingredients WHERE name = 'Salt'").fetchone()[0],
             "name": "Salt", "quantity": 0, "unit": "pinch"},
        ],
    }


def test_a_name_not_in_the_catalog_becomes_a_new_ingredient_and_no_category_means_the_first(conn, category):
    recipes.create(conn, {"name": "Lentil soup", "category_ids": [category("Soup")]})  # not listed
    import_id = ready(
        conn,
        {
            "kind": "recipe",
            "name": "Tofu bowl",
            "notes": "",
            "categories": [],
            "components": [
                {"name": "Smoked tofu", "quantity": 150, "unit": "g"},
                {"name": "Lentil soup", "quantity": 1, "unit": "cup"},
            ],
        },
    )

    draft = recipe_import.draft(conn, import_id)

    assert draft["category_ids"] == [category("Poke bowl")]
    assert draft["url"] is None
    assert draft["components"] == [
        {"type": "ingredient", "name": "Smoked tofu", "quantity": 150, "unit": "g"},
        {"type": "ingredient", "name": "Lentil soup", "quantity": 1, "unit": "cup"},
    ]


def test_only_a_ready_import_has_a_draft(conn):
    waiting = recipe_import.create(conn, {"text": PAGE}, person="me")

    with pytest.raises(RuleError) as refused:
        recipe_import.draft(conn, waiting["id"])
    assert refused.value.kind == INVALID
