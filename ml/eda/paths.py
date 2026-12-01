"""Where every file lives. The ml/eda and ml/training scripts all import their paths from here."""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

FIGLIB_DIR = REPO_ROOT / "datasets" / "hpwren" / "FIgLib"

EDA_OUTPUTS = REPO_ROOT / "ml" / "eda" / "outputs"
SEQUENCE_INDEX = EDA_OUTPUTS / "sequence_index.csv"
FRAME_TABLE = EDA_OUTPUTS / "frame_table.parquet"

ONSET_LABELS = REPO_ROOT / "ml" / "eda" / "labels" / "onset_labels.csv"
