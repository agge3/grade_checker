# Output Rubric Guidance

> Generated reference for the comments and conditions in
> [`output_rubric.txt`](output_rubric.txt). Edit the source rubric rather than
> this reference.

## Overall Program Output

**Aggregation:** `sum(cap=50)`

When any child rule is applied:

> The overall program output incurred one or more deductions.

### Test Cases Failed

**Aggregation:** `sum`

When any child rule is applied:

> One or more required test cases failed.

### O-TC1

When applied:

> Test case 1: expected `{expected}`; observed `{actual}`.

### O-TC2

When applied:

> Test case 2: expected `{expected}`; observed `{actual}`.

### Output Format

**Aggregation:** `sum(cap=20)`

When any child rule is applied:

> The program output did not follow the required format.

### Format Conflict

**Aggregation:** `select(1, highest_deduction)`

Select at most one applicable rule. The highest deduction is selected when
multiple rules are marked.

### OF-01

When selected:

> Missing required component: `{component}`.

### OF-02

When selected:

> `{component}` was `{actual}`; expected `{expected}`.

### OF-03

When selected:

> `{component}` used `{actual_format}`; expected `{required_format}`.
