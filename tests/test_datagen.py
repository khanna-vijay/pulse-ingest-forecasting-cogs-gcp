import numpy as np

from pulse.datagen import Dataset, GenConfig, generate
from pulse.model import date_to_day

from .conftest import SMALL


def test_seeded_generation_is_reproducible():
    a, b = generate(SMALL), generate(SMALL)
    assert np.array_equal(a.stream.events, b.stream.events)
    assert a.contracts == b.contracts
    c = generate(GenConfig(**{**SMALL.__dict__, "seed": 8}))
    assert not np.array_equal(a.tenant_minute_backfill[0, :1440], c.tenant_minute_backfill[0, :1440])


def test_archetype_mix_and_inventory(ds):
    kinds = set(ds.truth.archetype.values())
    assert kinds == {"flat", "growth", "bursty", "seasonal"}
    for t in ds.tenants:
        srcs = ds.sources_of(t.tenant_id)
        assert SMALL.sources_min <= len(srcs) <= SMALL.sources_max
        assert srcs[0].expected_interval_min == 1 and srcs[0].feeds_detections


def test_ground_truth_is_not_on_detector_inputs(ds):
    detector_fields = set(Dataset.__dataclass_fields__) - {"truth"}
    assert not {"archetype", "events", "breach_day", "trajectory"} & detector_fields
    assert all(t.segment for t in ds.tenants)  # tenants carry no archetype label


def test_injected_labels_fall_in_eval_window(ds):
    labels = [e for e in ds.truth.events if e.kind != "burst"]
    kinds = [e.kind for e in labels]
    assert kinds.count("parse") == SMALL.n_spikes // 3
    assert kinds.count("spike") == SMALL.n_spikes - SMALL.n_spikes // 3
    assert kinds.count("silence") == SMALL.n_silences
    for e in labels:
        assert SMALL.eval_start_minute <= e.start_minute < e.end_minute <= SMALL.end_minute


def test_silence_means_no_messages(ds):
    s = next(e for e in ds.truth.events if e.kind == "silence")
    k = ds.stream.catalog.index((s.tenant_id, s.source_id))
    m = ds.stream.minute[ds.stream.source_idx == k]
    assert not np.any((m >= s.start_minute) & (m < s.end_minute))


def test_batch_sources_upload_once_per_hour(ds):
    batch = [i for i, s in enumerate(ds.sources) if s.expected_interval_min > 15]
    for k in batch:
        m = ds.stream.minute[ds.stream.source_idx == k]
        assert np.all(m % 60 == 59)


def test_breach_truth_comes_from_trajectory(ds):
    breached = [t for t, d in ds.truth.breach_day.items() if d is not None]
    assert 1 <= len(breached) <= SMALL.n_breaches
    for tid, c in ds.contracts.items():
        traj, renewal = ds.truth.trajectory[tid], date_to_day(c.renewal_date)
        d = ds.truth.breach_day[tid]
        if d is None:  # everyone else stays at least 10% below licence until renewal
            assert traj[:renewal].max() <= 0.9 * c.licensed_eps + 1
        else:
            assert traj[d] > c.licensed_eps >= traj[:d].max()
            assert 30 <= renewal - d <= 120
