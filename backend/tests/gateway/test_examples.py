import json
import os
import shlex
import subprocess
import sys
from contextlib import closing

from .support import BASE
from .test_access import login


def test_examples_against_mock(inference):
    _, engine, *_ = inference
    user, _, _, key = login(engine, "developer")
    with closing(user):
        guide = user.get("me/models?include_examples=true").json()
    assert guide["base_url"] == BASE + "/v1"
    env = dict(os.environ, HUAXIN_API_KEY=key["Authorization"].split()[1], PYTHONIOENCODING="utf8")
    count = 0
    for row in guide["documentation"]:
        for item in row["examples"]:
            shell = item["lang"] == "bash"
            code = item["code"]
            cmd = (
                shlex.split(code)
                if shell
                else [sys.executable, "-I", "-X", "utf8", "-B", "-c", code]
            )
            proc = subprocess.run(cmd, env=env, capture_output=True, timeout=25, check=False)
            assert proc.returncode == 0, (item["title"], proc.stderr[-500:])
            output = proc.stdout.decode()
            assert "total_tokens" in output
            if row["model_type"] == "embedding":
                if shell:
                    assert [len(i["embedding"]) for i in json.loads(output)["data"]] == [2560, 2560]
                else:
                    assert "0 2560" in output
            if row["model_type"] == "reranker":
                if shell:
                    assert json.loads(output)["results"][0]["index"] == 1
                else:
                    assert "1 1.0" in output
            count += 1
    assert count == 12
