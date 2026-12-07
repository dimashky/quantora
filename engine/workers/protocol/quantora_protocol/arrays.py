"""Arrow IPC files for one array. Shape and dtype live in the schema metadata."""

import json
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.ipc as ipc

_NUMPY = {"float64": np.float64, "int64": np.int64}
_ARROW = {"float64": pa.float64(), "int64": pa.int64()}


def write_array(path: Path, values: np.ndarray) -> None:
    array = np.ascontiguousarray(values)
    if array.dtype == np.float64:
        dtype = "float64"
    elif array.dtype == np.int64:
        dtype = "int64"
    else:
        raise ValueError(f"Only float64 and int64 arrays cross the protocol, not {array.dtype}.")
    column = pa.array(array.reshape(-1), type=_ARROW[dtype])
    table = pa.table({"values": column})
    table = table.replace_schema_metadata(
        {
            b"quantora.shape": json.dumps(list(array.shape)).encode(),
            b"quantora.dtype": dtype.encode(),
        }
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    with pa.OSFile(str(path), "wb") as sink, ipc.new_file(sink, table.schema) as writer:
        writer.write_table(table)


def read_array(path: Path, root: Path) -> np.ndarray:
    """Load an array that stays inside `root`. A symlink out of `root` is refused."""
    root_resolved = root.resolve()
    resolved = path.resolve()
    if resolved != root_resolved and root_resolved not in resolved.parents:
        raise ValueError(f"path escapes the run directory: {resolved.name}")
    with pa.memory_map(str(resolved), "r") as source:
        table = ipc.open_file(source).read_all()
    meta = table.schema.metadata or {}
    shape = json.loads(meta[b"quantora.shape"])
    dtype_name = meta[b"quantora.dtype"].decode()
    values = np.asarray(table.column("values").to_numpy(), dtype=_NUMPY[dtype_name])
    return values.reshape(shape)
