"""Small column store for the frozen central count only. No file or sheet loaders."""
from types import SimpleNamespace

import numpy as np


def notna(value):
    return value is not None and not (isinstance(value, float) and np.isnan(value))


def to_numeric(values, errors):
    return values.astype(float)


class Column(np.ndarray):
    @property
    def iloc(self):
        return self

    def reset_index(self, drop):
        return self

    def items(self):
        return enumerate(self)

    def pow(self, exponent):
        return np.power(self, exponent)

    def clip(self, lower):
        return np.maximum(self, lower)


class DataFrame:
    """Only the row/column operations exercised by the compiled primary functions."""
    def __init__(self, data=None, index=None, columns=None):
        self._cols = {}
        self.index = range(len(data)) if data is not None else (index if index is not None else range(0))
        if columns is not None:
            for j, key in enumerate(columns):
                self[key] = data[:, j]
        elif data:
            for key in data[0]:
                self[key] = [row[key] for row in data]

    @property
    def empty(self):
        return not self.index

    @property
    def columns(self):
        return self._cols.keys()

    @property
    def loc(self):
        return self

    @property
    def at(self):
        return self

    def __len__(self):
        return len(self.index)

    def __getitem__(self, key):
        if isinstance(key, tuple):
            i, field = key
            return self._cols[field][i]
        if isinstance(key, list):
            frame = DataFrame(index=self.index)
            frame._cols = {k: self._cols[k] for k in key}
            return frame
        return self._cols[key]

    def __setitem__(self, key, value):
        if isinstance(key, tuple):
            i, field = key
            if isinstance(field, list):
                for j, name in enumerate(field):
                    self._cols[name][i] = value[:, j]
            else:
                self._cols[field][i] = value
            return
        if np.isscalar(value):
            value = np.full(len(self), value)
        self._cols[key] = np.asarray(value).view(Column)

    def copy(self):
        out = DataFrame(index=self.index)
        out._cols = {k: v.copy() for k, v in self._cols.items()}
        return out

    def to_numpy(self, copy=True):
        # Native numeric blocks are column contiguous. Reduction order matters.
        return np.asarray(list(self._cols.values())).T

    def sum(self, axis):
        return self.to_numpy().sum(axis=axis)

    def clip(self, lower):
        return DataFrame(np.maximum(self.to_numpy(), lower), self.index, self.columns)

    def iterrows(self):
        for i in self.index:
            yield i, {k: v[i].item() if isinstance(v[i], np.generic) else v[i]
                      for k, v in self._cols.items()}

    def itertuples(self, index=False):
        for _, row in self.iterrows():
            yield SimpleNamespace(**row)
