import torch
from torch import nn


class CyclicRelativePosition(nn.Module):
    def __init__(self, encoder: nn.Module, lengths: dict[int, int]):
        super().__init__()
        self.encoder = encoder
        self.lengths = lengths

    def forward(self, residue_index, asym_id, sym_id, entity_id, token_index, rows=None):
        span = slice(*rows) if rows is not None else slice(None)
        left = asym_id[:, span, None]
        period = torch.zeros_like(left)
        for chain, length in self.lengths.items():
            period = torch.where(left == chain, length, period)
        delta = residue_index[:, span, None] - residue_index[:, None, :]
        wrap = (left == asym_id[:, None, :]) & (period > 0) & (2 * delta.abs() > period)
        radius = self.encoder.n_relative_residx_bins
        index = (delta - delta.sign() * period + radius).clamp(0, 2 * radius)

        def replace_positions(module, args):
            features, = args
            position = features[..., :2 * radius + 2]
            position.masked_fill_(wrap.unsqueeze(-1), 0)
            position.scatter_add_(-1, index.unsqueeze(-1), wrap.to(position.dtype).unsqueeze(-1))

        with self.encoder.embed.register_forward_pre_hook(replace_positions):
            return self.encoder(residue_index, asym_id, sym_id, entity_id, token_index, rows=rows)
