"""Deterministic PyTorch task template for AlphaEvolve.

This example evolves a small MLP architecture and optimizer settings on a fixed
synthetic regression problem. Replace the data and metric with your own validated
training/validation split. Never evaluate on your final test set.
"""

import math

import torch
from torch import nn

# EVOLVE-BLOCK-START
HIDDEN_SIZE = 32
DROPOUT = 0.1
LEARNING_RATE = 0.01
EPOCHS = 4


def build_model(input_dim, output_dim):
    return nn.Sequential(
        nn.Linear(input_dim, HIDDEN_SIZE),
        nn.ReLU(),
        nn.Dropout(DROPOUT),
        nn.Linear(HIDDEN_SIZE, output_dim),
    )


# EVOLVE-BLOCK-END


def evaluate():
    invalid = {"scores_to_maximize": {"validation_score": -1.0e9}}
    try:
        torch.manual_seed(0)
        torch.set_num_threads(1)
        input_dim = 8
        x = torch.randn(512, input_dim)
        true_weights = torch.linspace(-1.0, 1.0, input_dim)
        y = (x @ true_weights).unsqueeze(1)
        x_train, y_train = x[:384], y[:384]
        x_valid, y_valid = x[384:], y[384:]

        model = build_model(input_dim, 1)
        optimizer = torch.optim.Adam(model.parameters(), lr=LEARNING_RATE)
        loss_fn = nn.MSELoss()
        model.train()
        for _ in range(EPOCHS):
            optimizer.zero_grad()
            loss = loss_fn(model(x_train), y_train)
            loss.backward()
            optimizer.step()

        model.eval()
        with torch.no_grad():
            validation_loss = float(loss_fn(model(x_valid), y_valid))
        if not math.isfinite(validation_loss):
            return invalid
        return {
            "scores_to_maximize": {"validation_score": -validation_loss},
            "output_artifacts": {
                "hidden_size": HIDDEN_SIZE,
                "dropout": DROPOUT,
                "learning_rate": LEARNING_RATE,
                "epochs": EPOCHS,
                "validation_mse": validation_loss,
            },
        }
    except Exception:  # noqa: BLE001 - reject malformed evolved candidates
        return invalid
