import hashlib

from minemydinner.agent.request import (
    AGENT_PLANNER_PROMPT_VERSION,
    MAIN_PROMPT_VERSION,
    PROMPT_DIR,
    prompt_files,
)
from minemydinner.evaluation import memory as memory_eval
from minemydinner.evaluation import planning as planning_eval
from minemydinner.memory import extraction as memory_extraction
from minemydinner.prompt_hash import is_prompt_file, prompt_sha256


def test_prompt_hash_reads_crlf_as_lf(tmp_path):
    crlf, lf = tmp_path / "crlf.md", tmp_path / "lf.md"
    crlf.write_bytes(b"a\r\nb\n")
    lf.write_bytes(b"a\nb\n")
    expected = hashlib.sha256(b"a\nb\n").hexdigest()
    assert prompt_sha256(crlf) == prompt_sha256(lf) == expected


def test_runner_records_use_prompt_hash(tmp_path):
    from tests.test_planning_eval import _info

    class Config:
        tasks: dict = {}

    class Client:
        config = Config()

    conditions = planning_eval.agent_conditions(Client())
    assert conditions["prompt_sha256"] == prompt_sha256(PROMPT_DIR / f"{MAIN_PROMPT_VERSION}.md")
    assert conditions["planner_prompt_sha256"] == prompt_sha256(
        PROMPT_DIR / f"{AGENT_PLANNER_PROMPT_VERSION}.md"
    )
    recorded = _info(tmp_path)["conditions"]["prompt_files"]
    assert recorded == {path.name: prompt_sha256(path) for path in prompt_files()}
    files = memory_eval.prompt_files()
    assert files == {name: prompt_sha256(memory_extraction.PROMPT_DIR / name) for name in files}
    assert memory_eval.main_prompt_sha256() == prompt_sha256(
        PROMPT_DIR / f"{MAIN_PROMPT_VERSION}.md"
    )


def test_file_info_hashes_prompt_files_only_as_prompts(tmp_path):
    prompt = tmp_path / "prompts" / "x_v1.md"
    prompt.parent.mkdir()
    other = tmp_path / "cases.yaml"
    for path in (prompt, other):
        path.write_bytes(b"a\r\n")
    assert is_prompt_file(prompt) and not is_prompt_file(other)
    for module in (planning_eval, memory_eval):
        assert module._file_info(prompt)["sha256"] == hashlib.sha256(b"a\n").hexdigest()
        assert module._file_info(other)["sha256"] == hashlib.sha256(b"a\r\n").hexdigest()


def test_main_v4_lf_hash():
    assert prompt_sha256(PROMPT_DIR / "main_v4.md") == (
        "0d26ccb2d2147b892f5b3bc069a6870799f663679b5b8f60ed6154b9a844fcd1"
    )
