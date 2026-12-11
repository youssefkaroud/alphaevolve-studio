# A tree of asterisks

A small example of what Studio's local solver does. It answers a yes/no
question: which cells of a 4 by 5 grid get an asterisk?

- `make_task.py` writes `task.yaml`, the problem. A cell is worth +1 if it
  belongs to the tree and -1 if it does not. Two neighbouring cells that are
  not both part of the tree cost another 1 when both are filled.
- `show_tree.py` runs `python studio.py solve examples/tree_of_asterisks --json`
  and draws the answer.

## Run it

```
python examples/tree_of_asterisks/show_tree.py
```

```
$ python studio.py solve examples/tree_of_asterisks --json

  *
 ***
*****
  *

10 asterisks; the solver scored 10 and the best possible is 10.
The solver found the best tree.
```

## Change the tree

Edit `HEIGHT` or `TRUNK` in `make_task.py`, run `python make_task.py`, then run
`show_tree.py` again. The search takes up to 5000 cells. The tree stays small
because a search can stop short of the best tree on a large grid, and
`show_tree.py` says so when it does.

## What this is not

No model is called, no task code is executed, and nothing is sent anywhere. The
solver is the classical genetic search in `studio_search/`.
