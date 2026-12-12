from uuid import uuid4

import faiss
import numpy as np
import pytest

from retrace.ann import index_for, ivf_parameters, read_index, vector_ids, write_index
from retrace.index_catalog import Space
from retrace.vectors import add, hits


def test_plan_refuses_undertrained_codebooks():
    assert ivf_parameters(512, 5000) is None
    plan = ivf_parameters(384, 10000)
    assert 384 % plan.subquantizers == 0
    assert plan.training_size >= 39 * max(plan.nlist, 2 ** plan.bits)


def test_snapshot_checksum_and_two_tier_tombstones(tmp_path):
    a, b = uuid4(), uuid4()
    main, _ = index_for("hnsw", 2, 2)
    add(main, [22], [[1, 0]])
    file = tmp_path / "main.faiss"
    checksum = write_index(main, file)
    restored = read_index(file, checksum, 2)
    assert vector_ids(restored).tolist() == [22]
    space = Space(2)
    space.load(restored, 3, {22: a}, file.stat().st_size)
    space.put(b, [{"vector_id": 33, "data": np.array([.9, .1], dtype="<f4").tobytes()}])
    assert space.search([[1, 0]], 2) == [a, b]
    space.drop(a)
    assert space.search([[1, 0]], 2) == [b]
    with file.open("ab") as output:
        output.write(b"broken")
    with pytest.raises(ValueError, match="checksum"):
        read_index(file, checksum, 2)


def test_trained_ivfpq_returns_stable_ids():
    faiss.omp_set_num_threads(2)
    index, config = index_for("ivfpq", 32, 10000)
    from retrace.vectors import unit

    matrix = unit(np.random.default_rng(15).standard_normal((10000, 32), dtype=np.float32))
    index.train(matrix[:config["training_size"]])
    add(index, np.arange(100, 10100), matrix)
    assert len(vector_ids(index)) == 10000
    assert hits(index, matrix[0], 10)[0][0][0] == 100
