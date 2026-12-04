<!-- GENERATED RUBRIC GUIDANCE: EDIT THE SOURCE RUBRIC INSTEAD. -->
# Rubric Guidance
> Source rubric: [output_rubric.txt](output_rubric.txt)

## Overall Program Output — `output`

When `any_child_applied`:
> The overall program output incurred one or more deductions.

### Test Cases Failed — `test-cases-failed`
**Aggregation:** `sum`

When `any_child_applied`:
> One or more required test cases failed.

#### output.test-cases-failed.O-TC1
**Test case 1 produces an incorrect result** — deduct `10`.

When `applied`:
> Test case 1: expected {expected}; observed {actual}.

#### output.test-cases-failed.O-TC2
**Test case 2 produces an incorrect result** — deduct `10`.

When `applied`:
> Test case 2: expected {expected}; observed {actual}.

### Output Format — `output-format`
**Aggregation:** `sum(cap=20)`

When `any_child_applied`:
> The program output did not follow the required format.

#### Format Conflict
**Aggregation:** `select(1, highest_deduction)`

##### output.output-format.OF-01
**Required component is missing** — deduct `2`.

When `selected`:
> Missing required component: {component}.

##### output.output-format.OF-02
**Component has an incorrect value** — deduct `1`.

When `selected`:
> {component} was {actual}; expected {expected}.

##### output.output-format.OF-03
**Component has an incorrect format** — deduct `1`.

When `selected`:
> {component} used {actual_format}; expected {required_format}.
