# A study plan for three days

A small example of what Studio's local solver does. It answers a yes/no
question: which courses do you study when the hours are fewer than the courses
need?

- `make_task.py` writes `task.yaml`, the problem. Each course is one yes/no
  variable worth its value. The hours of the chosen courses, plus the hours
  left unused, must add up to the time available; every hour away from that
  total costs more than all the courses are worth together.
- `show_plan.py` runs `python studio.py solve examples/study_plan --json` and
  prints the courses, one line per day.

## Run it

```
python examples/study_plan/show_plan.py
```

```
$ python studio.py solve examples/study_plan --json

Day 1 (8 h): Mathematics 6 h, Physics 2 h
Day 2 (8 h): Physics 3 h, Economics 4 h, Computer science 1 h
Day 3 (8 h): Computer science 4 h, Statistics 3 h, Sports theory 1 h

6 courses, 24 of 24 hours, total value 42; the best possible value is 42.
The solver found the best plan.
```

## Use your own courses

Edit `COURSES` in `make_task.py`. Each line is `(name, hours, value)`: how long
the course takes, and how much it is worth to you. The value can be an exam
weight, a number of credits, or a priority from 1 to 10. Then run
`python make_task.py` and `python show_plan.py`.

The search takes up to 5000 yes/no variables. A time limit needs one pair
weight for every two variables, and a search may take a bounded number of
steps, so at 8 hours a day the default search takes at most 249 courses.
`make_task.py` refuses a longer list and says how many fit.

The search is weaker on a longer list. On ten random course lists (1 to 8 hours,
values 1 to 10) with 24 hours to fill, it found the best plan 9 times out of 10
for 15 courses, 10 out of 10 for 20, 9 out of 10 for 30, and 1 out of 10 for 50,
where it was 1 to 5 points short; at 100 courses it was 10 to 26 points short
every time. `show_plan.py` compares the answer with the best possible value and
says when it falls short.

A course's hours can be shared between days, as the plan above does for
Biology and Computer science.

## What this is not

No model is called, no task code is executed, and nothing is sent anywhere. The
solver is the classical genetic search in `studio_search/`. It searches, so it
can stop short of the best plan; `show_plan.py` compares the answer with the
best possible value, worked out separately, and says so when it falls short.
