import numpy as np

from pulse.archetypes import FEATURES, adjusted_rand_index, drift_flags, tenant_features, train_kmeans


def test_adjusted_rand_index():
    a = [0, 0, 1, 1, 2, 2]
    assert adjusted_rand_index(a, ["x", "x", "y", "y", "z", "z"]) == 1.0
    assert adjusted_rand_index(a, [0, 1, 0, 1, 0, 1]) < 0.1


def test_kmeans_separates_blobs_and_flags_drift():
    rng = np.random.default_rng(0)
    centers = np.eye(4, len(FEATURES)) * 10
    x = np.vstack([c + rng.normal(0, 0.3, (10, len(FEATURES))) for c in centers])
    truth = np.repeat(np.arange(4), 10)
    model = train_kmeans(x, k=4, seed=1)
    lab, _ = model.predict(x)
    assert adjusted_rand_index(truth, lab) == 1.0
    assert len(set(model.labels)) == 4
    moved = x.copy()
    moved[0] = centers[1]
    flags = drift_flags(model, x, moved)
    assert flags[0] and flags[1:].sum() == 0


def test_tenant_features_shape(ds, tables):
    f = tenant_features(tables.daily, ds.contracts, ds.config.days)
    assert f.shape == (len(ds.tenants), len(FEATURES)) and np.isfinite(f).all()
    assert (f[:, FEATURES.index("utilisation")] > 0).all()
