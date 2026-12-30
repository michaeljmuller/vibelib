"""Suggested tags: what the model is told, and what is kept of its answer."""

from web.ingest import llm, tagging

TAGS = [
    {"id": 1, "name": "fiction", "parent_ids": []},
    {"id": 2, "name": "fantasy", "parent_ids": [1]},
    {"id": 3, "name": "romance", "parent_ids": [1]},
    {"id": 4, "name": "romantasy", "parent_ids": [3, 2]},
    {"id": 5, "name": "litRPG", "parent_ids": [1]},
]


def test_a_name_that_is_not_in_the_list_is_dropped():
    assert tagging.ids_for(["litRPG", "swords and sorcery"], TAGS) == [5]


def test_case_and_spaces_do_not_matter():
    assert tagging.ids_for([" litrpg ", "LITRPG"], TAGS) == [5]


def test_a_broader_tag_is_dropped_at_any_distance():
    assert tagging.ids_for(["fiction", "fantasy", "romantasy", "litRPG"], TAGS) == [4, 5]


def test_a_loop_in_the_parents_ends():
    loop = [{"id": 1, "name": "a", "parent_ids": [2]}, {"id": 2, "name": "b", "parent_ids": [1]}]
    assert tagging.ids_for(["a"], loop) == []


def test_prompt_lists_every_tag_with_its_parents():
    lines = tagging.prompt(TAGS).splitlines()
    assert lines[-5:] == [
        "fiction", "fantasy < fiction", "romance < fiction",
        "romantasy < fantasy, romance", "litRPG < fiction",
    ]


def test_no_tags_means_no_second_system_block():
    assert tagging.prompt([]) is None
    assert len(llm._system("rules", None)) == 1
    assert [b["text"] for b in llm._system("rules", "tags")] == ["rules", "tags"]


def test_a_revision_gets_names_and_skips_a_deleted_tag():
    proposal = {"book": {"link": 9}, "tag_ids": [4, 99]}
    assert tagging.for_model(proposal, TAGS) == {"book": {"link": 9}, "tags": ["romantasy"]}
    assert proposal["tag_ids"] == [4, 99]
