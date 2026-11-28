from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

# Four result sets whose first injections share one acquisition time, as when
# the same injections are reprocessed into a second result set.
GROUPING_SCRIPT = r"""
import json
from datetime import datetime
from src.core.hplc_openlab import _group_injections_by_result_set

acquired = datetime(2026, 5, 11, 9, 0)
items = [
    {"_acquisition_sort": acquired, "source_relative": f"set{name}/inj.dx", "_result_set_key": f"key-{name}"}
    for name in "DACB"
]
grouping = _group_injections_by_result_set(items)
print(json.dumps([grouping.keys, grouping.ids]))
"""


def test_tied_result_sets_get_the_same_ids_under_every_hash_seed():
    outputs = set()
    for seed in ("0", "1", "2", "3", "4", "5", "6", "7"):
        completed = subprocess.run(
            [sys.executable, "-c", GROUPING_SCRIPT],
            cwd=REPO,
            env={**os.environ, "PYTHONHASHSEED": seed},
            capture_output=True,
            text=True,
            check=True,
        )
        outputs.add(completed.stdout.strip())
    assert len(outputs) == 1
    keys, ids = json.loads(outputs.pop())
    assert keys == ["key-A", "key-B", "key-C", "key-D"]
    assert ids == {"key-A": "R01", "key-B": "R02", "key-C": "R03", "key-D": "R04"}
