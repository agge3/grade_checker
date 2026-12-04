"""Parse structured grading rubrics and render grader checklists.

Top-level rubric sections partition the criteria. Sections and nested rule
groups aggregate leaf-rule deductions, while the rubric container has no
assignment-level cap.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Literal, TypeAlias, TypedDict
from urllib.parse import quote


Number: TypeAlias = int | float
AggregationName: TypeAlias = Literal["sum", "select"]


@dataclass(frozen=True)
class Aggregation:
    """Describe how a rubric group combines child deductions.

    :param name: The aggregation operation, either sum or select.
    :param cap: Optional maximum deduction produced by the operation.
    :param count: Maximum number of child deductions selected by select.
    :param selection: Selection policy used by select.
    """

    name: AggregationName
    cap: Number | None = None
    count: int | None = None
    selection: str | None = None

    def display(self) -> str:
        """Return the canonical grammar representation of this operation.

        :return: The aggregation text used in rubric documents.
        """
        if self.name == "sum":
            return "sum" if self.cap is None else f"sum(cap={self.cap:g})"
        selection = "" if self.selection is None else f", {self.selection}"
        return f"select({self.count}{selection})"


@dataclass(frozen=True)
class RubricComment:
    """Describe a conditional comment attached to a rubric node.

    :param condition: The condition that makes the comment applicable.
    :param lines: Comment-template lines extracted from source comments.
    """

    condition: str
    lines: tuple[str, ...]


@dataclass
class RubricRule:
    """Represent one selectable deduction rule.

    :param identifier: Stable short identifier for the issue.
    :param title: Human-readable description of the issue.
    :param deduction: Non-negative number of points deducted when applied.
    :param comments: Conditional comments available for the rule.
    """

    identifier: str
    title: str
    deduction: Number
    comments: list[RubricComment] = field(default_factory=list)
    automated_status: str | None = None
    automated_values: dict[str, str] = field(default_factory=dict)
    automated_evidence: tuple[str, ...] = ()
    local_identifier: str | None = None

    def __post_init__(self) -> None:
        """Retain the declaration-level identifier before scoping is applied.

        :return: None.
        """
        if self.local_identifier is None:
            self.local_identifier = self.identifier


class AutomatedFinding(TypedDict):
    """Store one normalized result produced by an automated checker."""

    id: str
    source: str
    check: str
    status: str
    values: dict[str, str]
    evidence: list[str]


@dataclass
class AutomatedRuleTemplate:
    """Describe a rubric rule family expanded from automated findings.

    :param identifier: Stable identifier prefix for generated rule instances.
    :param title: Human-readable description of the automated rule family.
    :param source: Producer name expected for matching findings.
    :param check: Finding check name that activates this template.
    :param collection: Finding collection name used for expansion.
    :param rule: Concrete rule template whose fields may contain placeholders.
    """

    identifier: str
    title: str
    source: str
    check: str
    collection: str
    rule: RubricRule


@dataclass
class RubricGroup:
    """Represent a hierarchical rule group within a rubric section.

    :param identifier: Local stable identifier for this group.
    :param title: Human-readable category or deduction-pool name.
    :param aggregation: Operation used to combine child deductions.
    :param children: Nested groups and leaf deduction rules.
    :param comments: Conditional comments available for the group.
    """

    identifier: str
    title: str
    aggregation: Aggregation
    children: list[RubricNode] = field(default_factory=list)
    comments: list[RubricComment] = field(default_factory=list)
    absolute_identifier: str | None = None
    is_rubric_container: bool = False


@dataclass
class RubricSection(RubricGroup):
    """Represent one scored, top-level portion of an assignment rubric.

    :param identifier: Stable local identifier for this section.
    :param title: Human-readable name shown in checklists and comments.
    :param aggregation: Operation used to combine deductions in the section.
    :param children: Rules and rule groups belonging only to this section.
    :param comments: Conditional section-level feedback templates.
    :param absolute_identifier: Fully scoped identifier assigned after parsing.
    """


RubricNode: TypeAlias = RubricSection | RubricGroup | RubricRule | AutomatedRuleTemplate


@dataclass(frozen=True)
class EvaluatedRubricComment:
    """Represent one conditional comment activated by a completed rubric.

    :param owner: Rule identifier or group title owning the comment.
    :param condition: Condition that activated the comment.
    :param lines: Comment-template lines to include in the compiled output.
    :param deduction: Leaf-rule deduction shown before the comment, or ``None``
        for group-level comments.
    :param depth: Rubric nesting depth used to indent the compiled comment.
    """

    owner: str
    condition: str
    lines: tuple[str, ...]
    deduction: Number | None = None
    depth: int = 0


@dataclass(frozen=True)
class RubricSectionEvaluation:
    """Describe one rubric section and its compiled comments.

    :param title: Section title taken from a root group's immediate child.
    :param aggregation: Deduction aggregation configured for the section.
    :param deduction: Effective section deduction after its aggregation.
    :param total_deduction: Section deduction before its own cap.
    :param comments: Active comments belonging to the section's subtree.
    """

    title: str
    aggregation: Aggregation | None
    deduction: Number
    total_deduction: Number
    comments: tuple[EvaluatedRubricComment, ...]


@dataclass(frozen=True)
class RubricEvaluation:
    """Describe the result of evaluating applied rubric rule identifiers.

    :param deduction: Aggregated deduction after caps and selections.
    :param applied_rule_ids: Leaf rules checked in the student record.
    :param selected_rule_ids: Leaf rules that contributed to the deduction.
    :param comments: Conditional comments activated by the evaluation.
    :param sections: Evaluated root-child sections used by comment compilation.
    """

    deduction: Number
    applied_rule_ids: frozenset[str]
    selected_rule_ids: frozenset[str]
    comments: tuple[EvaluatedRubricComment, ...]
    sections: tuple[RubricSectionEvaluation, ...] = ()


@dataclass(frozen=True)
class CompletedRubricChecklist:
    """Represent the editable grading data parsed from one Markdown checklist.

    :param applied_rule_ids: Rule identifiers marked as applied by the grader.
    :param additional_comments: Student-specific comments keyed by rule ID.
    :param overall_notes: Submission-level notes from the checklist.
    :param completed_section_ids: Section identifiers marked complete.
    :param section_ids: All section identifiers represented by the checklist.
    :param rubric_digest: SHA-256 digest recorded when the checklist was made.
    """

    applied_rule_ids: frozenset[str]
    additional_comments: dict[str, str]
    overall_notes: str
    completed_section_ids: frozenset[str]
    section_ids: frozenset[str]
    legacy_complete: bool
    rubric_digest: str | None

    @property
    def complete(self) -> bool:
        """Report whether every represented rubric section is complete.

        :return: Whether all section completion markers are checked.
        """
        if self.section_ids:
            return self.completed_section_ids >= self.section_ids
        return self.legacy_complete


@dataclass(frozen=True)
class _NodeEvaluation:
    """Carry raw and selected deductions through recursive rubric evaluation."""

    raw_deduction: Number
    effective_deduction: Number
    total_deduction: Number
    selected_rule_ids: frozenset[str]
    comments: tuple[EvaluatedRubricComment, ...]
    children: tuple[_NodeEvaluation, ...] = ()


_INDENT_WIDTH = 2
_GROUP_PREFIX = "group:"
_RUBRIC_PREFIX = "rubric:"
_SECTION_PREFIX = "rubric-section:"
_RULE_PREFIX = "rule:"
_COMMENT_PREFIX = "comment_if:"
_AUTO_RULE_PREFIX = "auto_rule:"
_CREATE_RULE_PREFIX = "create_rule:"
_COMMENT_TEXT_PREFIX = "__rubric_comment_text__:"
_CAP_PATTERN = re.compile(r"^sum\(cap=(?P<cap>[0-9]+(?:\.[0-9]+)?)\)$")
_SELECT_PATTERN = re.compile(
    r"^select\((?P<count>[1-9][0-9]*)(?:,\s*(?P<selection>[a-z_]+))?\)$"
)
# Match a rule checkbox and recover its stable identifier. The first two
# alternatives read older checklists that showed a bold identifier directly;
# the last reads the current linked title followed by an HTML metadata comment,
# keeping identifiers available to the parser without displaying them. The
# state and identifier captures drive grading selections and comment parsing.
_RULE_CHECKBOX_PATTERN = re.compile(
    r"^\s*-\s+\[(?P<state>[ xX])\]\s+"
    r"(?:\*\*(?P<plain_identifier>[^*]+)\*\*|"
    r"\[\*\*(?P<linked_identifier>[^*]+)\*\*\]\([^)]+\)|"
    r"\[[^]]+\]\([^)]+\)\s+<!--\s*RUBRIC-RULE:\s*"
    r"(?P<hidden_identifier>[A-Za-z0-9_.-]+)\s*-->)"
)
_SECTION_COMPLETION_PATTERN = re.compile(
    r"^\s*-\s+\[(?P<state>[ xX])\]\s+Section complete"
    r"\s+<!--\s*RUBRIC-SECTION:\s*(?P<identifier>[A-Za-z0-9_.-]+)\s*-->"
)
_LEGACY_COMPLETION_PATTERN = re.compile(
    r"^\s*Grading status:\s*\[(?P<state>[ xX])\]"
)
_DIGEST_PATTERN = re.compile(
    r"^\s*<!--\s*RUBRIC-SHA256:\s*(?P<digest>[0-9a-fA-F]{64})\s*-->\s*$"
)
_ADDITIONAL_COMMENT_PATTERN = re.compile(
    r"^\s*-\s+Additional comment:\s*(?P<text>.*)$"
)


def parse_rubric(text: str) -> RubricGroup:
    """Parse an indented rubric document into a structured rubric tree.

    :param text: Rubric text using the grammar documented in the rubric guide.
    :return: The parsed rubric container and its sections.
    :raises ValueError: If indentation, aggregation, rule, or comment syntax is
        invalid.
    """
    entries = _read_entries(text)
    if not entries:
        raise ValueError("Rubric is empty.")
    if entries[0][0] != 0:
        raise ValueError("The root rubric declaration must start at indentation 0.")

    root, next_index = _parse_node(entries, 0, 0, root=True)
    if not isinstance(root, RubricGroup):
        raise ValueError("The root rubric node must be a rubric container.")
    if next_index != len(entries):
        line_number = entries[next_index][2]
        raise ValueError(f"Unexpected rubric content on line {line_number}.")
    _assign_absolute_ids(root)
    _collect_rule_ids(root)
    return root


def expand_automated_rubric(
    rubric: RubricGroup,
    findings: list[AutomatedFinding],
) -> RubricGroup:
    """Expand automated rule templates into concrete rubric rules.

    :param rubric: Parsed rubric containing zero or more automated templates.
    :param findings: Automated results available for one submission.
    :return: A concrete rubric copy suitable for checklist rendering and scoring.
    :raises ValueError: If a finding has malformed values or a generated ID
        collides with another rubric rule.
    """
    def substitute(value: str, finding: AutomatedFinding) -> str:
        rendered = value
        metadata = {
            "finding.id": finding["id"],
            "finding.key": re.sub(
                r"[^A-Za-z0-9_-]+", "-", finding["id"]
            ).strip("-") or "finding",
            "finding.source": finding["source"],
            "finding.check": finding["check"],
            "finding.status": finding["status"],
        }
        for key, replacement in {**metadata, **finding["values"]}.items():
            rendered = rendered.replace("{" + key + "}", replacement)
            rendered = rendered.replace("{method." + key + "}", replacement)
        return rendered

    def expand_group(group: RubricGroup) -> RubricGroup:
        children: list[RubricNode] = []
        for child in group.children:
            if isinstance(child, RubricGroup):
                children.append(expand_group(child))
                continue
            if isinstance(child, RubricRule):
                children.append(child)
                continue
            matching = [
                finding for finding in findings
                if finding["source"] == child.source
                and finding["check"] == child.check
            ]
            for finding in matching:
                instance_id = substitute(
                    child.rule.local_identifier or child.rule.identifier,
                    finding,
                )
                instance_title = substitute(child.rule.title, finding)
                children.append(RubricRule(
                    instance_id,
                    instance_title,
                    child.rule.deduction,
                    [
                        RubricComment(
                            comment.condition,
                            tuple(substitute(line, finding) for line in comment.lines),
                        )
                        for comment in child.rule.comments
                    ],
                    finding["status"],
                    dict(finding["values"]),
                    tuple(finding["evidence"]),
                ))
        group_type = RubricSection if isinstance(group, RubricSection) else RubricGroup
        return group_type(
            group.identifier,
            group.title,
            group.aggregation,
            children,
            list(group.comments),
            group.absolute_identifier,
            group.is_rubric_container,
        )

    expanded = expand_group(rubric)
    _assign_absolute_ids(expanded)
    _collect_rule_ids(expanded)
    return expanded


def aggregate_deductions(
    aggregation: Aggregation,
    deductions: list[Number],
) -> Number:
    """Combine child deductions according to a rubric aggregation.

    :param aggregation: The operation and optional cap to apply.
    :param deductions: Non-negative child deduction amounts.
    :return: The combined non-negative deduction.
    :raises ValueError: If a deduction is negative or the aggregation is
        incomplete or unsupported.
    """
    if any(deduction < 0 for deduction in deductions):
        raise ValueError("Rubric deductions must be non-negative amounts.")

    if aggregation.name == "sum":
        result: Number = sum(deductions)
    elif aggregation.name == "select":
        if aggregation.count is None:
            raise ValueError("Select aggregation requires a selection count.")
        if aggregation.selection not in (None, "highest_deduction"):
            raise ValueError(
                f"Unsupported selection policy: {aggregation.selection}"
            )
        result = sum(sorted(deductions, reverse=True)[: aggregation.count])
    else:
        raise ValueError(f"Unsupported aggregation: {aggregation.name}")

    if aggregation.cap is not None:
        result = min(result, aggregation.cap)
    return result


def calculate_deduction(
    rubric: RubricGroup,
    applied_rule_ids: set[str],
) -> Number:
    """Calculate the sum of section deductions from selected leaf rule IDs.

    :param rubric: Rubric container holding the top-level sections.
    :param applied_rule_ids: Identifiers of leaf rules found in a submission.
    :return: The recursively aggregated deduction.
    :raises ValueError: If an applied identifier is not present in the rubric.
    """
    known_rule_ids = _collect_rule_ids(rubric)
    unknown_rule_ids = applied_rule_ids - known_rule_ids
    if unknown_rule_ids:
        unknown = ", ".join(sorted(unknown_rule_ids))
        raise ValueError(f"Applied rule ID(s) are not in the rubric: {unknown}.")

    def calculate_node(node: RubricNode) -> Number:
        if isinstance(node, RubricRule):
            return node.deduction if node.identifier in applied_rule_ids else 0
        child_deductions = [calculate_node(child) for child in node.children]
        return aggregate_deductions(node.aggregation, child_deductions)

    return calculate_node(rubric)


def evaluate_rubric(
    rubric: RubricGroup,
    applied_rule_ids: set[str],
) -> RubricEvaluation:
    """Evaluate selected deductions and retain their section-level trace.

    :param rubric: Rubric container holding the top-level sections.
    :param applied_rule_ids: Leaf rule identifiers marked by the grader.
    :return: Deduction, selected rules, and active conditional comments.
    :raises ValueError: If an applied identifier is not present in the rubric.
    """
    known_rule_ids = _collect_rule_ids(rubric)
    unknown_rule_ids = applied_rule_ids - known_rule_ids
    if unknown_rule_ids:
        unknown = ", ".join(sorted(unknown_rule_ids))
        raise ValueError(f"Applied rule ID(s) are not in the rubric: {unknown}.")

    def evaluate_node(
        node: RubricNode,
        selected: bool,
        depth: int = 0,
    ) -> _NodeEvaluation:
        if isinstance(node, RubricRule):
            applied = node.identifier in applied_rule_ids
            selected_rule = applied and selected
            raw_deduction = node.deduction if applied else 0
            effective_deduction = raw_deduction if selected else 0
            comments = _active_comments(
                node.identifier,
                node.comments,
                applied=applied,
                selected=selected_rule,
                any_child_applied=selected_rule,
                deduction=node.deduction,
                depth=depth,
            )
            return _NodeEvaluation(
                raw_deduction,
                effective_deduction,
                raw_deduction,
                frozenset({node.identifier} if selected_rule else set()),
                comments,
            )

        raw_children = [evaluate_node(child, True, depth + 1) for child in node.children]
        child_deductions = [child.raw_deduction for child in raw_children]
        selected_indices = _selected_child_indices(
            node.aggregation, child_deductions
        )
        effective_children = [
            evaluate_node(
                child,
                selected and (
                    index in selected_indices
                    if node.aggregation.name == "select"
                    else True
                ),
                depth + 1,
            )
            for index, child in enumerate(node.children)
        ]
        raw_deduction = aggregate_deductions(node.aggregation, child_deductions)
        total_deduction = (
            sum(child_deductions)
            if node.aggregation.name == "sum"
            else raw_deduction
        )
        selected_child_applied = any(
            child_deductions[index] > 0 for index in selected_indices
        )
        comments = _active_comments(
            node.title,
            node.comments,
            applied=raw_deduction > 0,
            selected=selected and raw_deduction > 0,
            any_child_applied=selected and selected_child_applied,
            deduction=None,
            depth=depth,
        )
        nested_comments = tuple(
            comment for child in effective_children for comment in child.comments
        )
        selected_rule_ids = frozenset(
            rule_id
            for child in effective_children
            for rule_id in child.selected_rule_ids
        )
        return _NodeEvaluation(
            raw_deduction,
            raw_deduction if selected else 0,
            total_deduction,
            selected_rule_ids,
            comments + nested_comments,
            tuple(effective_children),
        )

    result = evaluate_node(rubric, True)
    sections = tuple(
        RubricSectionEvaluation(
            child.title,
            child.aggregation,
            result.children[index].effective_deduction,
            result.children[index].total_deduction,
            result.children[index].comments,
        )
        if isinstance(child, RubricGroup)
        else RubricSectionEvaluation(
            child.title,
            None,
            result.children[index].effective_deduction,
            result.children[index].total_deduction,
            result.children[index].comments,
        )
        for index, child in enumerate(rubric.children)
    )
    return RubricEvaluation(
        result.effective_deduction,
        frozenset(applied_rule_ids),
        result.selected_rule_ids,
        result.comments,
        sections,
    )


def parse_completed_checklist(text: str) -> CompletedRubricChecklist:
    """Parse grader selections and notes from an editable Markdown checklist.

    :param text: Completed checklist text generated by this module.
    :return: Applied rules, additional comments, notes, and metadata.
    :raises ValueError: If a rule is selected more than once or a comment field
        is malformed.
    """
    applied_rule_ids: set[str] = set()
    listed_rule_ids: set[str] = set()
    additional_comments: dict[str, str] = {}
    complete = False
    rubric_digest: str | None = None
    overall_lines: list[str] = []
    in_overall_notes = False
    current_rule: str | None = None
    active_comment_rule: str | None = None
    completed_section_ids: set[str] = set()
    section_ids: set[str] = set()
    legacy_complete = False
    for raw_line in text.splitlines():
        digest_match = _DIGEST_PATTERN.match(raw_line)
        if digest_match:
            rubric_digest = digest_match.group("digest").lower()

        completion_match = _SECTION_COMPLETION_PATTERN.match(raw_line)
        if completion_match:
            identifier = completion_match.group("identifier")
            if identifier in section_ids:
                raise ValueError(
                    f"Rubric section '{identifier}' has more than one completion marker."
                )
            section_ids.add(identifier)
            if completion_match.group("state").lower() == "x":
                completed_section_ids.add(identifier)

        legacy_completion_match = _LEGACY_COMPLETION_PATTERN.match(raw_line)
        if legacy_completion_match:
            legacy_complete = legacy_completion_match.group("state").lower() == "x"

        rule_match = _RULE_CHECKBOX_PATTERN.match(raw_line)
        if rule_match:
            identifier = (
                rule_match.group("plain_identifier")
                or rule_match.group("linked_identifier")
                or rule_match.group("hidden_identifier")
                or ""
            ).strip()
            if identifier in listed_rule_ids:
                raise ValueError(f"Rubric rule '{identifier}' is listed more than once.")
            listed_rule_ids.add(identifier)
            if rule_match.group("state").lower() == "x":
                applied_rule_ids.add(identifier)
            current_rule = identifier
            active_comment_rule = None

        if raw_line.strip().casefold() == "## overall ta notes":
            in_overall_notes = True
            current_rule = None
            active_comment_rule = None
            continue

        comment_match = _ADDITIONAL_COMMENT_PATTERN.match(raw_line)
        if comment_match:
            if active_comment_rule is not None:
                raise ValueError(
                    f"Rubric rule '{active_comment_rule}' has more than one "
                    "additional comment field."
                )
            if current_rule is None:
                raise ValueError("Additional comment is not attached to a rubric rule.")
            identifier = current_rule
            value = comment_match.group("text").strip()
            additional_comments[identifier] = "" if _is_placeholder(value) else value
            active_comment_rule = identifier
            continue

        if active_comment_rule is not None:
            stripped = raw_line.strip()
            if stripped and not stripped.startswith(("-", "#", "<!--")):
                additional_comments[active_comment_rule] += (
                    "\n" if additional_comments[active_comment_rule] else ""
                ) + stripped
                continue
            active_comment_rule = None

        if in_overall_notes:
            stripped = raw_line.strip()
            if stripped and not stripped.startswith("<!--"):
                overall_lines.append(raw_line.rstrip())

    overall_notes = "\n".join(overall_lines).strip()
    return CompletedRubricChecklist(
        frozenset(applied_rule_ids),
        additional_comments,
        overall_notes,
        frozenset(completed_section_ids),
        frozenset(section_ids),
        legacy_complete,
        rubric_digest,
    )


def render_rubric_guidance(text: str, source_path: str) -> str:
    """Render master rubric comments and rules as linked Markdown guidance.

    :param text: Rubric text in the documented indented grammar.
    :param source_path: Relative path from the guidance file to the source
        rubric.
    :return: Markdown containing headings for stable checklist links.
    :raises ValueError: If text is not a valid rubric.
    """
    rubric = parse_rubric(text)
    lines = [
        "<!-- GENERATED RUBRIC GUIDANCE: EDIT THE SOURCE RUBRIC INSTEAD. -->",
        "# Rubric Guidance",
        f"> Source rubric: [{source_path}]({quote(source_path, safe='/#._-')})",
        "",
    ]
    lines.extend([f"## {rubric.title} — `{rubric.identifier}`", ""])
    _render_guidance_comments(rubric.comments, lines)
    if rubric.is_rubric_container:
        for child in rubric.children:
            if isinstance(child, RubricGroup):
                _render_guidance_group(child, lines, 3)
    elif all(isinstance(child, RubricGroup) for child in rubric.children):
        for child in rubric.children:
            _render_guidance_group(child, lines, 3)
    else:
        _render_guidance_group(rubric, lines, 3)
    return "\n".join(lines).rstrip() + "\n"


def render_rubric_checklist(
    text: str,
    guidance_path: str,
    student_name: str = "",
    rubric_digest: str | None = None,
    automated_findings: list[AutomatedFinding] | None = None,
    source_rubric_path: str | None = None,
) -> str:
    """Render a checkbox-only per-submission Markdown grading checklist.

    :param text: Rubric text in the documented indented grammar.
    :param guidance_path: Path from the checklist to the rubric used for
        section and rule links.
    :param student_name: Optional display name shown in the checklist heading.
    :param rubric_digest: Optional SHA-256 digest used to detect stale records.
    :param automated_findings: Automated results used to expand rule templates.
    :param source_rubric_path: Optional absolute path shown in the top-level
        source link; defaults to ``guidance_path``.
    :return: Markdown checklist with one completion task per section and rule checkboxes.
    :raises ValueError: If text is not a valid rubric.
    """
    rubric = parse_rubric(text)
    if automated_findings is not None:
        rubric = expand_automated_rubric(rubric, automated_findings)
    title = "# Rubric Checklist"
    if student_name:
        title += f" — {student_name}"
    guidance_url = quote(guidance_path, safe="/#._-~")
    source_url = quote(source_rubric_path or guidance_path, safe="/:#._-~")
    lines = [
        "<!-- GENERATED RUBRIC CHECKLIST: RULES COME FROM THE SOURCE RUBRIC. -->",
    ]
    if rubric_digest:
        lines.append(f"<!-- RUBRIC-SHA256: {rubric_digest} -->")
    lines.extend([
        title,
        "",
        "> Per-submission grading record. Check the rules that apply.",
        ">",
        f"> [Source rubric]({source_url})",
        "> Overall notes: [notes.txt](notes.txt)",
        "",
    ])
    if rubric.is_rubric_container or all(
        isinstance(child, RubricGroup) for child in rubric.children
    ):
        for child in rubric.children:
            if isinstance(child, RubricGroup):
                # Legacy root groups remain readable while their source files are migrated.
                _render_checklist_group(child, lines, 0, guidance_url, root=True)
    else:
        _render_checklist_group(rubric, lines, 0, guidance_url, root=True)
    return "\n".join(lines).rstrip() + "\n"


def render_compiled_comments(
    rubric_text: str,
    checklist: CompletedRubricChecklist,
    student_name: str,
    checklist_path: str,
    guidance_path: str,
    overall_notes: str | None = None,
    automated_findings: list[AutomatedFinding] | None = None,
) -> str:
    """Compile active rubric comments and TA notes for one submission.

    :param rubric_text: Authoritative rubric text.
    :param checklist: Parsed completed checklist record.
    :param student_name: Display name used in the output heading.
    :param checklist_path: Relative or display path to the checklist.
    :param guidance_path: Relative or display path to rubric guidance.
    :param overall_notes: Notes read from the student's notes file. When
        omitted, legacy notes parsed from the checklist are used.
    :param automated_findings: Automated results used to expand rule templates.
    :return: Sectioned Markdown comments with deduction summaries and TA notes.
    :raises ValueError: If the checklist contains an unknown rule identifier.
    """
    rubric = parse_rubric(rubric_text)
    if automated_findings is not None:
        rubric = expand_automated_rubric(rubric, automated_findings)
    evaluation = evaluate_rubric(rubric, set(checklist.applied_rule_ids))
    rules = _rule_map(rubric)
    rule_locations = _rule_locations(rubric)
    additional_by_section: list[list[EvaluatedRubricComment]] = [
        [] for _ in evaluation.sections
    ]
    for identifier, rule in rules.items():
        comment = checklist.additional_comments.get(identifier, "").strip()
        location = rule_locations.get(identifier)
        if not comment or location is None:
            continue
        section_index, depth = location
        additional_by_section[section_index].append(
            EvaluatedRubricComment(
                identifier,
                "additional",
                tuple(comment.splitlines()),
                rule.deduction,
                depth,
            )
        )

    lines = [
        f"# Rubric Comments — {student_name}",
        "",
        f"Checklist: [{checklist_path}]({quote(checklist_path, safe='/#._-')})  ",
        f"Rubric: [{guidance_path}]({quote(guidance_path, safe='/#._-')})  ",
        f"Calculated rubric deduction (audit only): -{_format_number(evaluation.deduction)}",
    ]
    root_comments = [comment for comment in evaluation.comments if comment.depth == 0]
    if root_comments:
        lines.extend(["", "## Overall Rubric Comments"])
        for comment in root_comments:
            _append_compiled_comment(lines, comment)

    for index, section in enumerate(evaluation.sections):
        section_comments = [
            *section.comments,
            *additional_by_section[index],
        ]
        if not section_comments:
            continue
        lines.extend(["", f"## {section.title}{_section_summary(section)}"])
        for comment in section_comments:
            _append_compiled_comment(lines, comment)

    lines.extend(["", "## Overall TA Notes"])
    notes = checklist.overall_notes if overall_notes is None else overall_notes.strip()
    lines.append(notes or "No overall TA notes were entered.")
    return "\n".join(lines).rstrip() + "\n"


def _append_compiled_comment(
    output: list[str],
    comment: EvaluatedRubricComment,
) -> None:
    """Append one indented blockquote to the compiled comments document.

    :param output: Mutable Markdown lines receiving the rendered comment.
    :param comment: Evaluated comment with its indentation and optional rule
        deduction metadata.
    """
    indentation = "  " * comment.depth
    deduction = (
        ""
        if comment.deduction is None or comment.deduction == 0
        else f"(-{_format_number(comment.deduction)}) "
    )
    for index, line in enumerate(comment.lines):
        prefix = deduction if index == 0 else ""
        output.append(f"{indentation}> {prefix}{line}")


def _section_summary(section: RubricSectionEvaluation) -> str:
    """Format the deduction summary appended to a compiled section heading.

    :param section: Evaluated root-child rubric section.
    :return: Markdown heading suffix describing the section deduction.
    """
    if (
        section.aggregation is not None
        and section.aggregation.cap is not None
        and section.total_deduction > section.deduction
    ):
        return (
            f" (capped: -{_format_number(section.deduction)}, "
            f"total: -{_format_number(section.total_deduction)})"
        )
    return f" (total: -{_format_number(section.total_deduction)})"


def _rule_locations(
    rubric: RubricGroup,
) -> dict[str, tuple[int, int]]:
    """Map each rule identifier to its section index and output depth.

    :param rubric: Root rubric whose immediate children define output sections.
    :return: Rule locations keyed by stable rule identifier.
    """
    locations: dict[str, tuple[int, int]] = {}
    pending: list[tuple[RubricNode, int, int]] = [
        (child, index, 1)
        for index, child in reversed(list(enumerate(rubric.children)))
    ]
    while pending:
        node, section_index, depth = pending.pop()
        if isinstance(node, RubricRule):
            locations[node.identifier] = (section_index, depth)
            continue
        pending.extend(
            (child, section_index, depth + 1)
            for child in reversed(node.children)
        )
    return locations


def _active_comments(
    owner: str,
    comments: list[RubricComment],
    *,
    applied: bool,
    selected: bool,
    any_child_applied: bool,
    deduction: Number | None,
    depth: int,
) -> tuple[EvaluatedRubricComment, ...]:
    """Return conditional comments whose evaluation predicates are true.

    :param owner: Rule identifier or group title owning the comments.
    :param comments: Conditional comments attached to the owner.
    :param applied: Whether the owner or rule was applied.
    :param selected: Whether the owner contributed after aggregation.
    :param any_child_applied: Whether an included child contributed.
    :param deduction: Leaf-rule deduction to show, or ``None`` for groups.
    :param depth: Rubric nesting depth used for output indentation.
    :return: Active comments in source order.
    """
    active: list[EvaluatedRubricComment] = []
    conditions = {
        "applied": applied,
        "selected": selected,
        "any_child_applied": any_child_applied,
    }
    for comment in comments:
        if conditions[comment.condition]:
            active.append(
                EvaluatedRubricComment(
                    owner,
                    comment.condition,
                    comment.lines,
                    deduction,
                    depth,
                )
            )
    return tuple(active)


def _selected_child_indices(
    aggregation: Aggregation,
    deductions: list[Number],
) -> set[int]:
    """Return child positions retained by a group's aggregation.

    :param aggregation: Group aggregation controlling child selection.
    :param deductions: Raw child deductions in source order.
    :return: Positions contributing to the selected-rule trace.
    """
    if aggregation.name == "sum":
        return set(range(len(deductions)))
    count = aggregation.count or 0
    return set(sorted(range(len(deductions)), key=lambda index: deductions[index], reverse=True)[:count])


def _format_number(value: Number) -> str:
    """Format an integer or decimal rubric amount without trailing zeroes.

    :param value: Numeric rubric amount to format.
    :return: Human-readable numeric text.
    """
    return f"{value:g}"


def _is_placeholder(value: str) -> bool:
    """Identify an untouched underline placeholder in a checklist field.

    :param value: Field text extracted from a Markdown checklist.
    :return: Whether the text contains only spaces and underscores.
    """
    return bool(value) and set(value) <= {"_", " "}


def _rule_map(group: RubricGroup) -> dict[str, RubricRule]:
    """Return leaf rubric rules in document order keyed by stable identifier.

    :param group: Root rubric group to traverse.
    :return: Mapping of rule identifiers to their rule definitions.
    """
    result: dict[str, RubricRule] = {}
    for child in group.children:
        if isinstance(child, RubricRule):
            result[child.identifier] = child
        else:
            result.update(_rule_map(child))
    return result


def _assign_absolute_ids(group: RubricGroup, ancestors: tuple[str, ...] = ()) -> None:
    """Assign absolute identifiers to a rubric tree from local declarations.

    :param group: Group whose identifier and descendants should be scoped.
    :param ancestors: Absolute identifier components inherited from parents.
    :return: None.
    :raises ValueError: If a declared identifier contains a separator or a rule
        identifier is empty.
    """
    if "." in group.identifier:
        raise ValueError(
            f"Rubric group ID '{group.identifier}' cannot contain '.'."
        )
    path = (*ancestors, *((group.identifier,) if group.identifier else ()))
    group.absolute_identifier = ".".join(path) or None
    for child in group.children:
        if isinstance(child, RubricGroup):
            _assign_absolute_ids(child, path)
            continue
        if isinstance(child, AutomatedRuleTemplate):
            local_identifier = child.rule.local_identifier or child.rule.identifier
            child.rule.identifier = ".".join((*path, local_identifier))
            child.rule.local_identifier = local_identifier
            continue
        local_identifier = child.local_identifier or child.identifier
        if not local_identifier or "." in local_identifier:
            raise ValueError(
                f"Rubric rule ID '{local_identifier}' must be non-empty and "
                "cannot contain '.'."
            )
        child.identifier = ".".join((*path, local_identifier))
        child.local_identifier = local_identifier


def _markdown_anchor(value: str) -> str:
    """Convert a heading value into a stable lowercase Markdown anchor.

    :param value: Heading or identifier to convert.
    :return: Lowercase dash-separated anchor text.
    """
    anchor = re.sub(r"[^a-z0-9]+", "-", value.casefold()).strip("-")
    return anchor or "rubric"


def _group_anchor(group: RubricGroup) -> str:
    """Return the Markdown anchor shared by group guidance and checklists.

    :param group: Group whose title and absolute ID identify the anchor.
    :return: Stable Markdown anchor text.
    """
    return _markdown_anchor(
        f"{group.title} {group.absolute_identifier or group.identifier}"
    )


def _render_guidance_group(
    group: RubricGroup,
    output: list[str],
    heading_level: int,
) -> None:
    """Append one group and its comments to the guidance document.

    :param group: Group to render.
    :param output: Mutable Markdown output lines.
    :param heading_level: Markdown heading level for the group.
    """
    level = "#" * min(heading_level, 6)
    identifier = f" — `{group.identifier}`" if group.identifier else ""
    output.extend([
        f"{level} {group.title}{identifier}",
        f"**Aggregation:** `{group.aggregation.display()}`",
        "",
    ])
    _render_guidance_comments(group.comments, output)
    for child in group.children:
        if isinstance(child, RubricGroup):
            _render_guidance_group(child, output, heading_level + 1)
        elif isinstance(child, AutomatedRuleTemplate):
            rule_level = "#" * min(heading_level + 1, 6)
            output.extend([
                f"{rule_level} {child.identifier}",
                f"**{child.title}** — expands for `{child.collection}`.",
                "",
            ])
            _render_guidance_comments(child.rule.comments, output)
        else:
            rule_level = "#" * min(heading_level + 1, 6)
            output.extend([
                f"{rule_level} {child.identifier}",
                f"**{child.title}** — deduct `{_format_number(child.deduction)}`.",
                "",
            ])
            _render_guidance_comments(child.comments, output)


def _render_guidance_comments(
    comments: list[RubricComment],
    output: list[str],
) -> None:
    """Append conditional comment templates to the guidance document.

    :param comments: Conditional comments to render.
    :param output: Mutable Markdown output lines.
    """
    for comment in comments:
        output.append(f"When `{comment.condition}`:")
        output.extend(f"> {line}" for line in comment.lines)
        output.append("")


def _render_checklist_group(
    group: RubricGroup,
    output: list[str],
    depth: int,
    guidance_url: str,
    *,
    root: bool = False,
) -> None:
    """Append one rubric group and editable rule fields to a checklist.

    :param group: Group to render.
    :param output: Mutable Markdown output lines.
    :param depth: Nested list depth for the group.
    :param guidance_url: Relative URL to the master guidance document.
    :param root: Whether this is the root group heading.
    """
    anchor = _group_anchor(group)
    if root:
        identifier = f" — `{group.identifier}`" if group.identifier else ""
        output.extend([
            f"## {group.title}{identifier}",
            "",
            f"> Deduction aggregation: `{group.aggregation.display()}`",
            "",
            f"- [ ] Section complete <!-- RUBRIC-SECTION: "
            f"{group.absolute_identifier or group.identifier or _markdown_anchor(group.title)} -->",
            f"- [Source rubric]({guidance_url}#{anchor})",
            "",
        ])
        child_depth = 0
    else:
        indentation = "  " * depth
        identifier = f" (`{group.identifier}`)" if group.identifier else ""
        output.extend([
            f"{indentation}- **{group.title}**{identifier} — "
            f"`{group.aggregation.display()}`",
            f"{indentation}  - [Source rubric]({guidance_url}#{anchor})",
        ])
        if group.aggregation.name == "select" and group.aggregation.count is not None:
            output.append(
                f"{indentation}  - Select at most {group.aggregation.count} applicable rule(s)."
            )
        output.append("")
        child_depth = depth + 1

    for child in group.children:
        if isinstance(child, RubricGroup):
            _render_checklist_group(child, output, child_depth, guidance_url)
            continue
        indentation = "  " * child_depth
        rule_anchor = _markdown_anchor(child.identifier)
        checkbox = "x" if child.automated_status == "fail" else " "
        deduction = f"(-{_format_number(child.deduction)}) "
        output.append(
            f"{indentation}- [{checkbox}] [{deduction}{child.title}]"
            f"({guidance_url}#{rule_anchor}) "
            f"<!-- RUBRIC-RULE: {child.identifier} -->"
        )
        if child.automated_status is not None:
            details = [f"status=`{child.automated_status.upper()}`"]
            if child.automated_evidence:
                evidence = ", ".join(
                    f"[{path}]({path})" for path in child.automated_evidence
                )
                details.append(f"evidence={evidence}")
            output.append(f"{indentation}  - Auto rule: {'; '.join(details)}")
        output.append("")


def _collect_rule_ids(group: RubricGroup) -> set[str]:
    """Collect all leaf rule identifiers below a rubric group.

    :param group: Group whose descendants should be inspected.
    :return: The set of rule identifiers found below the group.
    :raises ValueError: If an identifier appears more than once.
    """
    identifiers: set[str] = set()
    for child in group.children:
        if isinstance(child, RubricRule):
            if child.identifier in identifiers:
                raise ValueError(f"Duplicate rubric rule ID: {child.identifier}.")
            identifiers.add(child.identifier)
        elif isinstance(child, RubricGroup):
            identifiers.update(_collect_rule_ids(child))
        elif isinstance(child, AutomatedRuleTemplate):
            identifiers.add(child.rule.identifier)
    return identifiers


def _read_entries(text: str) -> list[tuple[int, str, int]]:
    """Read rubric declarations while handling source-language comments.

    :param text: Raw rubric text to inspect.
    :return: Tuples containing indentation, content, and one-based line number.
    :raises ValueError: If a line uses an invalid indentation width.

    Student-facing comment templates nested under ``comment_if`` use ``>`` as
    their marker. The ``//`` and ``/* ... */`` forms, including the ``/** ...
    */`` form commonly used by JSDoc, are internal TA comments and are ignored.
    Hash-prefixed lines are kept as ordinary rubric content and are rejected
    later; ``#`` belongs to the generated Markdown checklist, not the rubric
    source language.
    """
    entries: list[tuple[int, str, int]] = []
    block_mode: str | None = None
    block_start_line: int | None = None
    comment_context_indent: int | None = None

    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        content_start, indentation = _leading_indentation(raw_line)
        if block_mode is None and indentation % _INDENT_WIDTH:
            raise ValueError(
                f"Rubric indentation on line {line_number} must use two-space "
                "levels or tabs."
            )
        content = raw_line[content_start:].strip()
        if not content:
            continue

        if block_mode is not None:
            close_index = content.find("*/")
            if close_index < 0:
                continue
            block_mode = None
            block_start_line = None
            content = content[close_index + 2 :].strip()
            if not content:
                continue

        if comment_context_indent is not None and indentation <= comment_context_indent:
            comment_context_indent = None

        if comment_context_indent is not None and content.startswith("//"):
            continue

        if comment_context_indent is not None and content.startswith(">"):
            comment_text = content[1:].strip()
            entries.append(
                (
                    indentation,
                    _COMMENT_TEXT_PREFIX + comment_text,
                    line_number,
                )
            )
            continue

        if content.startswith("/*"):
            block_mode = "ignored"
            opener_length = 3 if content.startswith("/**") else 2
            block_content = content[opener_length:]
            close_index = block_content.find("*/")
            if close_index < 0:
                block_start_line = line_number
                continue
            block_mode = None
            block_start_line = None
            content = block_content[close_index + 2 :].strip()
            if not content:
                continue

        visible_parts: list[str] = []
        remaining = content
        while remaining:
            line_comment_index = remaining.find("//")
            block_comment_index = remaining.find("/*")
            comment_indices = [
                index
                for index in (line_comment_index, block_comment_index)
                if index >= 0
            ]
            if not comment_indices:
                visible_parts.append(remaining)
                break

            comment_index = min(comment_indices)
            visible_parts.append(remaining[:comment_index])
            if comment_index == line_comment_index:
                break

            block_mode = "ignored"
            block_start_line = line_number
            remaining = remaining[comment_index + 2 :]
            close_index = remaining.find("*/")
            if close_index < 0:
                break
            block_mode = None
            block_start_line = None
            remaining = remaining[close_index + 2 :]

        visible_content = "".join(visible_parts).strip()
        if not visible_content:
            continue
        entries.append((indentation, visible_content, line_number))
        if visible_content.startswith(_COMMENT_PREFIX):
            comment_context_indent = indentation
    if block_mode is not None:
        raise ValueError(
            f"Unterminated block comment starting on rubric line {block_start_line}."
        )
    return entries


def _leading_indentation(raw_line: str) -> tuple[int, int]:
    """Measure leading spaces and tabs using rubric indentation units.

    :param raw_line: One raw rubric source line.
    :return: A character offset and visual width for the leading indentation.

    A tab represents one rubric level, equivalent to two spaces. Mixed tabs and
    spaces are accepted when their combined width is a whole number of rubric
    levels; this lets editors with different indentation settings share files.
    """
    content_start = len(raw_line) - len(raw_line.lstrip(" \t"))
    leading = raw_line[:content_start]
    indentation = sum(
        _INDENT_WIDTH if character == "\t" else 1
        for character in leading
    )
    return content_start, indentation


def _parse_node(
    entries: list[tuple[int, str, int]],
    index: int,
    expected_indent: int,
    *,
    root: bool = False,
) -> tuple[RubricNode, int]:
    """Parse one rubric declaration and its indented children.

    :param entries: Non-empty rubric entries with indentation metadata.
    :param index: Index of the node to parse.
    :param expected_indent: Required indentation for the node.
    :param root: Whether this declaration is the rubric document container.
    :return: The parsed node and the next unconsumed entry index.
    :raises ValueError: If the node or any child has invalid syntax.
    """
    indentation, content, line_number = entries[index]
    if indentation != expected_indent:
        raise ValueError(
            f"Expected indentation {expected_indent} on rubric line {line_number}; "
            f"found {indentation}."
        )

    if root and content.startswith(_RUBRIC_PREFIX):
        node = _parse_rubric_header(content, line_number)
    elif content.startswith(_SECTION_PREFIX):
        if root:
            raise ValueError("A rubric section cannot be the root declaration.")
        node = _parse_section_header(content, line_number)
    elif content.startswith(_AUTO_RULE_PREFIX):
        return _parse_automated_rule(entries, index, expected_indent)
    elif content.startswith(_GROUP_PREFIX):
        node: RubricNode = _parse_group_header(content, line_number)
    elif content.startswith(_RULE_PREFIX):
        node = _parse_rule_header(content, line_number)
    else:
        raise ValueError(
            f"Rubric line {line_number} must begin with 'rubric:', "
            "'rubric-section:', 'group:', 'rule:', or 'auto_rule:'."
        )

    index += 1
    while index < len(entries) and entries[index][0] > expected_indent:
        child_indent, child_content, child_line = entries[index]
        if child_indent != expected_indent + _INDENT_WIDTH:
            raise ValueError(
                f"Rubric line {child_line} skips an indentation level."
            )
        if child_content.startswith(_COMMENT_PREFIX):
            comment, index = _parse_comment(entries, index, child_indent)
            node.comments.append(comment)
            continue
        if not isinstance(node, RubricGroup):
            raise ValueError(
                f"Rule '{node.identifier}' cannot contain nested rubric nodes "
                f"on line {child_line}."
            )
        is_rubric = root and content.startswith(_RUBRIC_PREFIX)
        if child_content.startswith(_SECTION_PREFIX) and not is_rubric:
            if isinstance(node, RubricSection):
                raise ValueError(
                    f"Rubric section cannot contain another section on line {child_line}."
                )
            raise ValueError(
                f"Rubric section on line {child_line} must be a direct child "
                "of the rubric container."
            )
        if is_rubric and not child_content.startswith(_SECTION_PREFIX):
            raise ValueError(
                f"Rubric line {child_line} must begin with 'rubric-section:' "
                "under the rubric container."
            )
        child, index = _parse_node(entries, index, child_indent)
        node.children.append(child)

    if isinstance(node, RubricGroup) and not node.children and not root:
        raise ValueError(f"Group '{node.title}' has no child rules.")
    if root and not node.children:
        raise ValueError(f"Rubric '{node.title}' has no rubric sections.")
    if root and content.startswith(_RUBRIC_PREFIX) and any(
        not isinstance(child, RubricSection) for child in node.children
    ):
        raise ValueError("Every direct child of a rubric must be a rubric section.")
    if isinstance(node, RubricRule) and not node.comments:
        raise ValueError(
            f"Rule '{node.identifier}' on rubric line {line_number} must include "
            "at least one student-facing comment."
        )
    return node, index


def _parse_rubric_header(content: str, line_number: int) -> RubricGroup:
    """Create the non-scoring container for a rubric document.

    :param content: Stripped rubric declaration text.
    :param line_number: Source line used in validation errors.
    :return: A rubric container with neutral sum aggregation.
    :raises ValueError: If the declaration does not contain an ID and title.
    """
    parts = [part.strip() for part in content[len(_RUBRIC_PREFIX):].split("|")]
    if len(parts) != 2 or not all(parts):
        raise ValueError(
            f"Rubric on line {line_number} must use 'id | title'."
        )
    return RubricGroup(
        parts[0], parts[1], Aggregation("sum"), is_rubric_container=True
    )


def _parse_section_header(content: str, line_number: int) -> RubricSection:
    """Create a scored top-level rubric section.

    :param content: Stripped rubric-section declaration text.
    :param line_number: Source line used in validation errors.
    :return: An empty section ready to receive rules or rule groups.
    :raises ValueError: If the section declaration is malformed.
    """
    parts = [part.strip() for part in content[len(_SECTION_PREFIX):].split("|")]
    if len(parts) != 3 or not all(parts):
        raise ValueError(
            f"Rubric section on line {line_number} must use "
            "'id | title | aggregation'."
        )
    return RubricSection(
        parts[0], parts[1], _parse_aggregation(parts[2], line_number)
    )


def _parse_automated_rule(
    entries: list[tuple[int, str, int]],
    index: int,
    expected_indent: int,
) -> tuple[AutomatedRuleTemplate, int]:
    """Parse one expandable automated-rule declaration.

    :param entries: Non-empty rubric entries with indentation metadata.
    :param index: Index of the automated-rule declaration.
    :param expected_indent: Indentation of the declaration.
    :return: Parsed template and the next unconsumed entry index.
    :raises ValueError: If metadata or the generated rule declaration is absent.
    """
    _, content, line_number = entries[index]
    header = content[len(_AUTO_RULE_PREFIX):].strip()
    parts = [part.strip() for part in header.split("|")]
    if len(parts) != 2 or not all(parts):
        raise ValueError(
            f"Automated rule on rubric line {line_number} must use 'id | title'."
        )
    identifier, title = parts
    index += 1
    metadata: dict[str, str] = {}
    generated_rule: RubricRule | None = None
    while index < len(entries) and entries[index][0] > expected_indent:
        indentation, child_content, child_line = entries[index]
        if indentation != expected_indent + _INDENT_WIDTH:
            raise ValueError(f"Rubric line {child_line} skips an indentation level.")
        if child_content.startswith(("source:", "check:", "for:")):
            key, value = (part.strip() for part in child_content.split(":", 1))
            if not value:
                raise ValueError(f"Automated rule metadata on line {child_line} is empty.")
            metadata[key] = value
            index += 1
            continue
        if child_content.startswith(_CREATE_RULE_PREFIX):
            payload = child_content[len(_CREATE_RULE_PREFIX):].strip()
            rule_parts = [part.strip() for part in payload.split("|")]
            if len(rule_parts) != 3 or not all(rule_parts):
                raise ValueError(
                    f"create_rule on rubric line {child_line} must use "
                    "'id | title | deduction=N'."
                )
            rule_id, rule_title, deduction_text = rule_parts
            if not deduction_text.startswith("deduction="):
                raise ValueError(f"create_rule on rubric line {child_line} must declare deduction=N.")
            generated_rule = RubricRule(
                rule_id,
                rule_title,
                _parse_number(deduction_text[len("deduction="):], child_line),
            )
            index += 1
            while index < len(entries) and entries[index][0] > indentation:
                comment, index = _parse_comment(
                    entries, index, entries[index][0]
                )
                generated_rule.comments.append(comment)
            continue
        raise ValueError(f"Unexpected automated-rule content on line {child_line}.")
    missing = [key for key in ("source", "check", "for") if key not in metadata]
    if missing or generated_rule is None:
        details = ", ".join(missing) if missing else "create_rule"
        raise ValueError(f"Automated rule '{identifier}' is missing {details}.")
    if not generated_rule.comments:
        raise ValueError(f"create_rule for '{identifier}' must include a comment_if block.")
    return AutomatedRuleTemplate(
        identifier, title, metadata["source"], metadata["check"], metadata["for"],
        generated_rule,
    ), index


def _parse_group_header(content: str, line_number: int) -> RubricGroup:
    """Parse a group declaration into a rubric group.

    :param content: Stripped group declaration text.
    :param line_number: Source line used in validation errors.
    :return: A rubric group without children.
    :raises ValueError: If the declaration is malformed.
    """
    payload = content[len(_GROUP_PREFIX):].strip()
    parts = [part.strip() for part in payload.split("|")]
    if len(parts) == 2 and all(parts):
        title, aggregation_text = parts
        return RubricGroup(
            "",
            title,
            _parse_aggregation(aggregation_text, line_number),
        )
    if len(parts) != 3 or not all(parts):
        raise ValueError(
            f"Group on rubric line {line_number} must use "
            "'id | title | aggregation'."
        )
    identifier, title, aggregation_text = parts
    return RubricGroup(
        identifier,
        title,
        _parse_aggregation(aggregation_text, line_number),
    )


def _parse_rule_header(content: str, line_number: int) -> RubricRule:
    """Parse a leaf rule declaration into a rubric rule.

    :param content: Stripped rule declaration text.
    :param line_number: Source line used in validation errors.
    :return: A rubric rule without comments.
    :raises ValueError: If the declaration is malformed.
    """
    payload = content[len(_RULE_PREFIX):].strip()
    parts = [part.strip() for part in payload.split("|")]
    if len(parts) != 3 or not all(parts):
        raise ValueError(
            f"Rule on rubric line {line_number} must use "
            "'id | title | deduction=N'."
        )
    identifier, title, deduction_text = parts
    if not deduction_text.startswith("deduction="):
        raise ValueError(
            f"Rule on rubric line {line_number} must declare deduction=N."
        )
    deduction = _parse_number(deduction_text[len("deduction="):], line_number)
    return RubricRule(identifier, title, deduction)


def _parse_aggregation(text: str, line_number: int) -> Aggregation:
    """Parse a group aggregation expression.

    :param text: Aggregation expression such as sum(cap=20).
    :param line_number: Source line used in validation errors.
    :return: The parsed aggregation.
    :raises ValueError: If the expression is unsupported or malformed.
    """
    if text == "sum":
        return Aggregation("sum")
    cap_match = _CAP_PATTERN.fullmatch(text)
    if cap_match:
        return Aggregation(
            "sum",
            cap=_parse_number(cap_match.group("cap"), line_number),
        )
    select_match = _SELECT_PATTERN.fullmatch(text)
    if select_match:
        selection = select_match.group("selection") or "highest_deduction"
        if selection != "highest_deduction":
            raise ValueError(
                f"Unsupported selection policy '{selection}' on line {line_number}."
            )
        return Aggregation(
            "select",
            count=int(select_match.group("count")),
            selection=selection,
        )
    raise ValueError(f"Unsupported aggregation '{text}' on line {line_number}.")


def _parse_number(text: str, line_number: int) -> Number:
    """Parse a non-negative integer or decimal rubric amount.

    :param text: Numeric text to parse.
    :param line_number: Source line used in validation errors.
    :return: The parsed integer or floating-point amount.
    :raises ValueError: If the text is not a valid non-negative number.
    """
    try:
        value: Number = int(text) if text.isdigit() else float(text)
    except ValueError as error:
        raise ValueError(
            f"Invalid numeric value '{text}' on line {line_number}."
        ) from error
    if value < 0:
        raise ValueError(f"Numeric value on line {line_number} cannot be negative.")
    return value


def _parse_comment(
    entries: list[tuple[int, str, int]],
    index: int,
    expected_indent: int,
) -> tuple[RubricComment, int]:
    """Parse a conditional comment and its source-comment text lines.

    :param entries: Non-empty rubric entries with indentation metadata.
    :param index: Index of the comment_if declaration.
    :param expected_indent: Indentation of the declaration.
    :return: The parsed comment and the next unconsumed entry index.
    :raises ValueError: If the condition or comment text is malformed.
    """
    _, content, line_number = entries[index]
    condition = content[len(_COMMENT_PREFIX):].strip()
    if condition not in {"applied", "selected", "any_child_applied"}:
        raise ValueError(
            f"Unsupported comment condition '{condition}' on line {line_number}."
        )

    index += 1
    comment_lines: list[str] = []
    while index < len(entries) and entries[index][0] > expected_indent:
        indentation, comment_text, comment_line = entries[index]
        if indentation != expected_indent + _INDENT_WIDTH:
            raise ValueError(
                f"Comment text on line {comment_line} must be one level below "
                "comment_if."
            )
        if not comment_text.startswith(_COMMENT_TEXT_PREFIX):
            raise ValueError(
                f"Comment text on line {comment_line} must start with >."
            )
        comment_lines.append(comment_text[len(_COMMENT_TEXT_PREFIX):])
        index += 1
    if not comment_lines:
        raise ValueError(
            f"Comment condition on line {line_number} has no student-facing "
            "comment text."
        )
    return RubricComment(condition, tuple(comment_lines)), index


def _render_group(
    group: RubricGroup,
    output: list[str],
    depth: int,
    *,
    root: bool = False,
) -> None:
    """Append one group and its descendants to Markdown output.

    :param group: Group to render.
    :param output: Mutable output lines receiving Markdown text.
    :param depth: Current Markdown list indentation depth.
    :param root: Whether the group is the document's root heading.
    """
    code_marker = chr(96)
    if root:
        output.append(
            f"# {group.title} — {code_marker}{group.aggregation.display()}"
            f"{code_marker}"
        )
    else:
        output.append(
            f"{'  ' * depth}- **{group.title}** — "
            f"{code_marker}{group.aggregation.display()}{code_marker}"
        )
    _render_comments(group.comments, output, depth + (0 if root else 1))
    child_depth = depth if root else depth + 1
    for child in group.children:
        if isinstance(child, RubricGroup):
            _render_group(child, output, child_depth)
        else:
            indentation = "  " * child_depth
            output.append(
                f"{indentation}- [ ] **{child.identifier}** {child.title} "
                f"— deduct {code_marker}{child.deduction:g}{code_marker}"
            )
            _render_comments(child.comments, output, child_depth + 1)


def _render_comments(
    comments: list[RubricComment],
    output: list[str],
    depth: int,
) -> None:
    """Append conditional comment templates to Markdown output.

    :param comments: Comment declarations attached to one rubric node.
    :param output: Mutable output lines receiving Markdown text.
    :param depth: List indentation depth for the comment entries.
    """
    indentation = "  " * depth
    for comment in comments:
        output.append(
            f"{indentation}- _Comment if "
            f"{chr(96)}{comment.condition}{chr(96)}:_"
        )
        for line in comment.lines:
            output.append(f"{indentation}  - {line}")
