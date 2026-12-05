---
type: Rules
title: Site-model parameter rules
description: The parameters WDK executes but ApiCommonModel defines - the phyletic profile pattern's LIKE grammar, why a wrong pattern is never refused and returns whatever the ortholog-less branch yields, why this parameter's own published default is an expression from another site, why a search that offers the same criterion twice unions the two halves, why an OrthoMCL clade can hold no genome, why an OrthoMCL upper bound never matches a group with no protein of its list, why OrthoMCL drops an expression's parentheses and reads AND before OR, and why a clade in a species list means every genome under it.
tags: [wdk-alignment, rules, parameters, site-model, apicommonmodel, phyletic-profile, radio-params]
generated: { by: claude-code/opus-5, at: 2026-08-14T00:00:00Z }
verified: { by: claude-code/fable-5, at: 2026-08-17T00:00:00Z }
status: stable
---

# WDK-SITE - parameters WDK runs and does not define

A parameter declared in
[ApiCommonModel](https://github.com/VEuPathDB/ApiCommonModel/tree/301b2be012af713411e9b0e216ed93c51d04c239/)
has a grammar WDK cannot see. WDK validates it as a string, of a length, against a regex if
one is declared, and stops
([WDK-PARAM-010](parameters-and-vocabularies.md)). Everything about what the string *means*
lives in the site model, and every rule in this file is sourced there rather than in the
WDK repository. That is why this is a namespace of its own and not more `WDK-PARAM`
entries: the falsifier is a different repository.

The explainer these rules come from is
[site-model-parameters](../model/site-model-parameters.md).

### WDK-SITE-001 - `profile_pattern` is a SQL `LIKE` pattern over a colon-joined species census, not a delimited list

- class: CONTRACT
- upstream: https://github.com/VEuPathDB/ApiCommonModel/blob/301b2be012af713411e9b0e216ed93c51d04c239/Model/lib/wdk/model/questions/queries/geneQueries.xml#L2239-L2266
- anchor: src/veupathdb/domain/parameters/phyletic.py:canonical_census_pattern
- status: ENFORCED by tests/unit/rules/test_site_model_parameter_rules.py::test_wdk_site_001_the_pattern_wraps_and_separates_its_tokens_with_the_wildcard

`GenesByOrthologPattern`'s query uses the parameter twice, and the second use is the
search:

```sql
                AND $$profile_pattern$$ not like '%:Y%'
...
              WHERE gpp.profile_string LIKE $$profile_pattern$$
```

`apidb.PhylogeneticProfile.profile_string` is a census over every species in the OrthoMCL
clade tree. **The `%` characters are the `LIKE` wildcard, not a separator**, and the tokens
between them are `code:Y` for present and `code:N` for absent. There is no token for the
third state of the user model - "no constraints" is a species left out of the pattern, and
the wildcards step over it.

The reference client builds exactly that string, and it is the only place in
web-monorepo that writes this parameter
([GenesByOrthologPattern.tsx#L154-L178](https://github.com/VEuPathDB/web-monorepo/blob/63d1705463d553c0ac19ee577c1b09666597b903/packages/sites/genomics-site/webapp/wdkCustomization/js/client/components/questions/GenesByOrthologPattern.tsx#L154-L178)):
`` `%${profilePatternLeaves.join('%')}%` ``, with the empty selection written as the single
character `%` rather than as the empty string.

Measured live on plasmodb.org on 2026-08-14, holding `organism` at *P. falciparum* 3D7,
the census structure is directly visible. `auva` is the immediate successor of `atum` in
code order among the vocabulary's 818 species codes, and `_` is the single-character `LIKE`
wildcard, so:

| Probe | `totalCount` | Reads as |
|---|---|---|
| `%atum:Y_auva%` | 474 | exactly one character between the two |
| `%atum:Y__auva%`, `%atum:Y___auva%` | 0 | not two, not three |
| `%atum:Y:auva%` | 474 | that character is `:` |
| `%atum:Y.auva%`, `%atum:Y*auva%`, `%atum:Y+auva%`, and the same with a tab and a newline | 0 | none of those |
| `%atum:Y %`, `%atum:Y,%`, `%atum:Y|%`, `%atum:Y;%`, `%atum:Y-%` | 0 | nor space, comma, pipe, semicolon or hyphen anywhere after a token |

The census is therefore a single colon-joined run of alternating codes and states.

A client never needs the separator, because `%` covers it. It is recorded because knowing
the value is a substring match over a census is what makes every other rule here follow,
and a reader who thinks `%` is a delimiter will reinvent all of them.

**I could not find any upstream document that states this grammar in prose, and this rule
is therefore a reconstruction** - from the SQL, from the client's template, and from live
measurement, in that order. What was searched: the parameter's `<help>`, the search's
`<description>`
([geneQuestions.xml#L2574-L2588](https://github.com/VEuPathDB/ApiCommonModel/blob/301b2be012af713411e9b0e216ed93c51d04c239/Model/lib/wdk/model/questions/geneQuestions.xml#L2574-L2588),
which describes the three states and the radio buttons and says nothing about the string),
every comment in the surrounding XML, and the three markdown files ApiCommonModel carries
at this sha, none of which is about this search. The genomics-site component contains no
comments at all. A prose statement may exist somewhere outside the four pinned
repositories; none was found in them.

### WDK-SITE-002 - A wrong `profile_pattern` is never refused; it silently returns whatever the ortholog-less branch yields for that organism

- class: SILENT
- upstream: https://github.com/VEuPathDB/ApiCommonModel/blob/301b2be012af713411e9b0e216ed93c51d04c239/Model/lib/wdk/model/questions/queries/geneQueries.xml#L2239-L2266
- anchor: src/veupathdb/domain/parameters/phyletic.py:encode_profile_pattern
- status: ENFORCED by tests/unit/rules/test_site_model_parameter_rules.py::test_wdk_site_002_an_included_species_is_written_as_the_matching_state
There is nothing to parse. The parameter is a `stringParam` with `number="false"`, no
`regex`, and `length="4000"`, so
[`StringParam.validateValue`](https://github.com/VEuPathDB/WDK/blob/e534d2e6a5119165e1742c7a9e07a371217ddda5/Model/src/main/java/org/gusdb/wdk/model/query/param/StringParam.java#L171-L202)
has exactly one check to apply to it - the length cap - and any string under 4000
characters passes. The value then goes to `LIKE`, which does not fail on a pattern that
matches nothing.

This client refuses three shapes before the value leaves it, all of them read in
`domain/parameters/phyletic.py`. `read_census` reads the value as a run of
`code:Y` / `code:N` tokens and returns no states for any other shape, and
`census_states` answers that with a 422 - which is what prose, OrthoMCL
syntax and the published default get. A code that states two states is a 422 of its own,
naming the repeated code, because one species has one state in the census;
`canonical_census_pattern` raises it when the pattern is stated. A code the phyletic tree does not
carry is a second 422, raised by `validate_phyletic_codes`. All three run at
`set_criterion` time as well, from
`veupathdb-mcp: src/veupathdb_mcp/catalog/param_validation.py`, because the
pattern the model states is otherwise accepted by the pre-flight and refused one tool call
later. Guarded by
`tests/unit/wdk/test_strategy_api_base.py`,
`veupathdb-mcp: tests/unit/catalog/test_param_validation_phyletic.py`
and `pathfinder: apps/api/src/strategist/tests/unit/test_phyletic_conformance.py`.

That narrows the ways in rather than closing them. A pattern built from real codes in the
right order and the wrong states is well formed, reaches WDK, and comes back as a count;
the bare `%` is legal and matches every census. What changed the odds is upstream of the
wire rather than at it: the pattern is no longer written by hand but derived from the two
species lists
([WDK-SITE-006](#wdk-site-006---included_species-and-excluded_species-never-reach-the-query-and-are-the-only-state-the-reference-client-reads-back)).

**But the answer is not therefore empty, and this is the part that makes the rule
`SILENT` rather than merely annoying.** The query is a `UNION` of two branches, and the
first one does not use `LIKE` at all - it inspects the pattern *string* and, if the string
contains no `:Y`, returns every ortholog-less protein-coding gene for the selected
organism:

```sql
-- branch 1, lines 2243-2251
              WHERE group_id IS NULL
                AND (gene_type = 'protein coding' OR gene_type = 'protein coding gene')
                AND $$profile_pattern$$ not like '%:Y%'
             UNION
-- branch 2, lines 2253-2261
              WHERE gpp.profile_string LIKE $$profile_pattern$$
```

That guard is correct for its intended purpose: a pattern of pure exclusions means "absent
from these species, *or* not in any ortholog group". It is also indiscriminate. It cannot
distinguish a deliberate all-`:N` pattern from a typo, from OrthoMCL syntax, from prose.

So the failure mode is not "returns zero". It is:

**A wrong pattern containing no `:Y` returns exactly the ortholog-less protein-coding gene
set for the chosen organism, under a name that claims to be a phyletic profile result.**

Live on plasmodb.org and toxodb.org on 2026-08-14, with `organism` fixed at *P.
falciparum* 3D7 and *T. gondii* ME49. The `:Y` column is what decides which branches run:

| `profile_pattern` | has `:Y` | branches | plasmodb.org | toxodb.org |
|---|---|---|---|---|
| `%hsap:Y%` | yes | 2 only | 200, **2042** | 200, **2595** |
| `%zzzz:Y%` - unknown code | yes | 2 only | 200, **0** | 200, **0** |
| `%MAMM:Y%` - clade code | yes | 2 only | 200, **0** | 200, **0** |
| `hsap=1T` | **no** | **1 only** | 200, **0** | 200, **0** |
| `hsap>=1T` | **no** | **1 only** | 200, **0** | 200, **0** |
| `hsap=0T` | **no** | **1 only** | 200, **0** | 200, **0** |
| `not a pattern at all` | **no** | **1 only** | 200, **0** | 200, **0** |
| `""` | - | none | **422** `Cannot be empty.` | not re-run |

The only refusal is the empty string, and it is refused for a reason that has nothing to do
with the grammar: `allowEmptyValue` is false, so WDK's own emptiness check fires before the
value reaches the query.

**The zeros in the four `:Y`-free rows are a property of these organisms, not of the
pattern.** Each of those four ran branch 1 and branch 1 came back empty, which means these
organisms have no ortholog-less protein-coding genes - not that the pattern was rejected.
The two `:Y`-bearing zeros are different and are intrinsic: branch 1 was excluded, branch 2
genuinely matched nothing.

**I could not produce a non-zero branch 1, and that is a limit of the measurement rather
than a refutation.** `hsap=1T` isolates branch 1 exactly - no `:Y`, and no census can equal
those seven characters - and it returned 0 on **eleven organisms across both sites**: *P.
falciparum* 3D7, *P. vivax* P01, *P. berghei* ANKA, *P. adleri* G01, *Haemoproteus
tartakovskyi* SISKIN1, *Hepatocystis* sp. ex *Piliocolobus tephrosceles* 2019, *T. gondii*
ME49, *T. gondii* ARI, *Cyclospora cayetanensis* NF1_C8, *Eimeria acervulina* Houghton,
*Besnoitia besnoiti* Bb-Ger1. Eleven organisms on two of the twelve sites is not evidence
that the set is empty everywhere, and the SQL is explicit that it need not be.

**Read the rule as a ceiling, not as an observation.** A converter that reasons "wrong
syntax gives zero, and zero is visible" is relying on a data coincidence that the model
does not promise. A plausible non-zero count from a meaningless pattern is the worst answer
this search can give, and nothing in the query prevents it.

The compare against OrthoMCL is worth carrying, because it shows this is a choice rather
than a platform limit. `GroupsByPhyleticPattern.phyletic_expression` on orthomcl.org
*parses* its input, and on 2026-08-14 it answered **HTTP 500 `Internal Error`** to both
`%hsap:Y%` and `not a pattern at all`. A parsed grammar fails loudly. A `LIKE` grammar
cannot.

### WDK-SITE-003 - `profile_pattern`'s published `initialDisplayValue` is an expression from another site's grammar, and it returns zero

- class: SILENT
- upstream: https://github.com/VEuPathDB/ApiCommonModel/blob/301b2be012af713411e9b0e216ed93c51d04c239/Model/lib/wdk/model/questions/params/geneParams.xml#L4873-L4879
- anchor: src/veupathdb/domain/parameters/specs.py:fill_site_set_defaults
- status: ENFORCED by tests/unit/domain/parameters/test_specs.py::TestTheFillIsNamed::test_a_hidden_default_is_reported
The declaration is six lines and it contains the same string twice:

```xml
    <stringParam name="profile_pattern"
                 visible="false" length="4000"
                 prompt="Profile Pattern" number="false">
      <help>Example: 'hsap=1T'</help>
      <suggest default="hsap=1T"/>
    </stringParam>
```

WDK republishes the `suggest default` as `initialDisplayValue`, so on both sites
`GET /record-types/transcript/searches/GenesByOrthologPattern` reports
`initialDisplayValue: "hsap=1T"` with `isVisible: false` and `allowEmptyValue: false` -
a hidden, required parameter whose only published value returns nothing
([WDK-SITE-002](#wdk-site-002---an-unparseable-profile_pattern-is-a-200-with-zero-rows-not-an-error)).

**`hsap=1T` is not a broken pattern and not an older syntax. It is a correct expression in
a different parameter's grammar.** OrthoMCL's
`GroupsByPhyleticPattern.phyletic_expression` uses `code`/operator/count with an optional
`T`, joined by ` AND `. The ortho-site client builds exactly those shapes
([phyleticPattern.ts#L186-L193](https://github.com/VEuPathDB/web-monorepo/blob/63d1705463d553c0ac19ee577c1b09666597b903/packages/sites/ortho-site/webapp/wdkCustomization/js/client/utils/phyleticPattern.ts#L186-L193)):
`${node.abbrev}=${node.speciesCount}T`, `${node.abbrev}>=1T`, `${node.abbrev}=0T`.
ApiCommonModel's own tooling calls that OrthoMCL endpoint and url-escapes `=`, `>`, `<` and
`:` on the way
([phyleticPatternWebService.pl#L82-L84](https://github.com/VEuPathDB/ApiCommonModel/blob/301b2be012af713411e9b0e216ed93c51d04c239/Model/bin/phyleticPatternWebService.pl#L82-L84),
[#L97-L111](https://github.com/VEuPathDB/ApiCommonModel/blob/301b2be012af713411e9b0e216ed93c51d04c239/Model/bin/phyleticPatternWebService.pl#L97-L111)).

Live on orthomcl.org on 2026-08-14, `phyletic_expression` publishes
`initialDisplayValue: "EUKA>=5T AND hsap>=10"`, and the same search answers **200 with
9691 groups** for `hsap=1T`. The string is valid there and worthless here.

Nothing in the pinned repositories explains how it arrived in this parameter. That is a
statement about where it was looked for - `geneParams.xml`, `geneQueries.xml`,
`geneQuestions.xml`, `Model/bin` in ApiCommonModel, and both site clients in web-monorepo -
and not a claim that no explanation exists.

The general lesson is
[WDK-PARAM-010](parameters-and-vocabularies.md): `initialDisplayValue` is what the spec
holds, the spec was filled from an unvalidated model default, and nothing anywhere promises
a default returns rows. The anchor is this client's `fill_site_set_defaults`, which
does the reasonable thing for a site-set required parameter and, on this one parameter,
chooses the science.

### WDK-SITE-004 - The tokens of a `profile_pattern` must be in ascending code order or the pattern matches nothing

- class: SILENT
- upstream: https://github.com/VEuPathDB/web-monorepo/blob/63d1705463d553c0ac19ee577c1b09666597b903/packages/sites/genomics-site/webapp/wdkCustomization/js/client/components/questions/GenesByOrthologPattern.tsx#L154-L178
- anchor: src/veupathdb/domain/parameters/phyletic.py:canonical_census_pattern
- status: ENFORCED by tests/unit/rules/test_site_model_parameter_rules.py::test_wdk_site_004_the_tokens_are_written_in_ascending_code_order

`%A%B%` under `LIKE` means "A, then later B". The stored census lists codes in ascending
order of the code, so two correct tokens in the wrong relative order describe a census that
cannot exist.

Measured on plasmodb.org on 2026-08-14, three pairs, each sent both ways:

| Pattern | `totalCount` |
|---|---|
| `%atum:Y%bant:Y%` | 387 |
| `%bant:Y%atum:Y%` | **0** |
| `%atum:Y%hsap:Y%` | 399 |
| `%hsap:Y%atum:Y%` | **0** |
| `%wsuc:Y%yepe:Y%` | 310 |
| `%yepe:Y%wsuc:Y%` | **0** |

The first pair repeats on toxodb.org: 473 and 0.

**All three pairs were chosen because tree order and code order disagree on them.**
`phyletic_term_map` is emitted as a depth-first walk of the clade tree, in which `bant`
precedes `atum` and `yepe` precedes `wsuc`. Sorting by that order produces a pattern that
matches nothing. The census is in code order, not in vocabulary order, and a converter that
preserves the order the vocabulary handed it is wrong on every pair like these.

The reference client gets this right by construction: `.sort()` with no comparator, applied
to the bare codes before the `:Y`/`:N` suffix is appended, in the cited block.

**This rule has no upstream that can refute it, and that has to be said in the rule rather
than only in the explainer.** `apidb.PhylogeneticProfile.profile_string` is loaded by code
outside the four pinned repositories; nothing in ApiCommonModel, WDK, web-monorepo or
ApiCommonWebsite states what order its codes are in. The pinned citation above is the
client's `.sort()`, which is evidence of intent and not of the stored data. The ordering
requirement itself rests entirely on the six measurements in the table, and it is
falsifiable only by re-running them. If the table is ever rebuilt in a different order this
rule becomes false and no gate can notice. Re-run: the six patterns above against
`GenesByOrthologPattern` with `organism` at *P. falciparum* 3D7, expecting non-zero for the
ascending form of each pair and 0 for the reverse.

This client sorts in one place. `domain/parameters/phyletic.py:encode_profile_pattern` emits
the tokens sorted, so every pattern the authoring path produces is in census order by
construction, and `canonical_census_pattern` re-orders a stated pattern, expanding its
clades when the tree can be read. A step write sends the pattern as given. Re-measured on plasmodb.org on 2026-09-04:
`%hsap:Y%atum:Y%` pushed through `create_step` reads back off the stored step as
`%atum:Y%hsap:Y%`. Both name the stored census as the reason, which is
worth keeping in the code, because the plausible wrong reason - that OrthoMCL requires
alphabetical entries - points a reader at a different site running a different grammar that
requires no such thing
([WDK-SITE-003](#wdk-site-003---profile_patterns-published-initialdisplayvalue-is-an-expression-from-another-sites-grammar-and-it-returns-zero)).

### WDK-SITE-005 - Only lowercase leaf species codes appear in the census; a clade code is case-sensitively absent

- class: SILENT
- upstream: https://github.com/VEuPathDB/ApiCommonModel/blob/301b2be012af713411e9b0e216ed93c51d04c239/Model/lib/wdk/model/questions/params/geneParams.xml#L8247-L8281
- anchor: src/veupathdb/domain/parameters/phyletic.py:leaf_states
- status: ENFORCED by tests/unit/domain/parameters/test_phyletic.py::TestLeafStates::test_a_clade_becomes_its_leaves

The vocabulary is `phyletic_term_map`, whose backing query walks `apidb.orthomclclade` and
returns `three_letter_abbrev` as the term. It contains both kinds of node. Counted with
`jq` over the live response on both sites on 2026-08-14: **865** entries, no duplicates,
**818** whose term is all-lowercase and **47** all-uppercase, none mixed. Every term is
four characters except the uppercase root `ALL`, which is three - so the column name
`three_letter_abbrev` is wrong about its own contents for 864 of 865 rows. The companion
`phyletic_indent_map` holds 864 on both sites, one fewer.

Only the species codes appear in the census. `%MAMM:Y%` returns **0** on plasmodb.org and
on toxodb.org, while `%hsap:Y%` returns 2042 and 2595. `MAMM` is a genuine term of the
parameter's own vocabulary and it matches nothing, because the match is a substring test
rather than a lookup.

The same reason makes it case-sensitive: `%HSAP:Y%` returns 0 where `%hsap:Y%` returns
2042.

The expansion has one implementation, and both paths call it. `PhyleticTree.leaf_states`
pushes each selection down to the species the census holds: the authoring path reaches it
through `derive_binding`, and a stated pattern through `canonical_census_pattern`. A value
is canonical once, when it is stated, so a step write sends the pattern as given. The code
check is `validate_phyletic_codes`, called before the expansion, so a stated code the tree
does not carry is a 422 rather than a token that matches nothing (`tests/unit/wdk/test_strategy_api_base.py`,
`veupathdb-mcp: tests/unit/catalog/test_param_validation_phyletic.py`).

The other half - that the codes written are the ones the vocabulary carries, whatever case
the proposal used - is asserted rather than left to construction:
`tests/unit/domain/parameters/test_phyletic.py::TestResolvingTerms::test_labels_are_case_insensitive_and_lists_are_read`
pins `resolve_terms(["mammalia", "PFAL"]).codes` to `["MAMM", "pfal"]`, so a lowercase clade
name comes back uppercase and an uppercase species name comes back lowercase, each in the
case the census requires.

So a term being in `phyletic_term_map` is not evidence that it can be used, and this is the
one rule here that a naive "validate against the vocabulary" step gets exactly backwards -
it would accept `MAMM` and produce a silent zero. Expand a clade to its leaves first. The
reference client does it structurally, filtering on
`nodeMap[term].children.length === 0`; leaf-versus-clade is not a field on the vocabulary
and has to be read off `phyletic_indent_map` by comparing a code's depth with the next
code's.

An unknown code behaves identically to a clade code: `%zzzz:Y%` is 200 with 0 on both
sites. Nothing distinguishes "you used a group name", "you used a code that does not
exist", and "no gene matches". Both of those zeros are intrinsic rather than
organism-dependent - each pattern carries a `:Y`, so the ortholog-less branch of
[WDK-SITE-002](#wdk-site-002---a-wrong-profile_pattern-is-never-refused-it-silently-returns-whatever-the-ortholog-less-branch-yields-for-that-organism)
is excluded and only the `LIKE` branch can contribute.

**Like [WDK-SITE-004](#wdk-site-004---the-tokens-of-a-profile_pattern-must-be-in-ascending-code-order-or-the-pattern-matches-nothing), the census half of this rule rests on measurement alone.** The pinned
citation above is the vocabulary query, which proves what terms exist and says nothing
about which of them the stored string contains. That a clade code is absent from the census
is a live finding on two sites and nothing in the four pinned repositories can confirm or
refute it. Re-run: `%MAMM:Y%` against `GenesByOrthologPattern`, expecting 0 where
`%hsap:Y%` is non-zero.

### WDK-SITE-006 - `included_species` and `excluded_species` never reach the query, and are the only state the reference client reads back

- class: CONTRACT
- upstream: https://github.com/VEuPathDB/ApiCommonModel/blob/301b2be012af713411e9b0e216ed93c51d04c239/Model/lib/wdk/model/questions/params/geneParams.xml#L4884-L4894
- anchor: src/veupathdb/domain/parameters/phyletic.py:species_lists
- status: ENFORCED by tests/unit/domain/parameters/test_phyletic.py::TestTheLists::test_highest_nodes_comma_joined

Both parameters declare their own irrelevance - "List of included species (for
documentation only)" - and the SQL bears it out: the query's only parameter substitutions
are `$$profile_pattern$$` and `$$organism$$`.

That reading is correct and incomplete. In the reference client these two are the
**primary** state and `profile_pattern` is derived from them. The genomics-site form seeds
its tri-state map from `included_species` and `excluded_species`
([GenesByOrthologPattern.tsx#L132-L142](https://github.com/VEuPathDB/web-monorepo/blob/63d1705463d553c0ac19ee577c1b09666597b903/packages/sites/genomics-site/webapp/wdkCustomization/js/client/components/questions/GenesByOrthologPattern.tsx#L132-L142)),
decoding each with `getSpeciesTerms`
([#L90-L101](https://github.com/VEuPathDB/web-monorepo/blob/63d1705463d553c0ac19ee577c1b09666597b903/packages/sites/genomics-site/webapp/wdkCustomization/js/client/components/questions/GenesByOrthologPattern.tsx#L90-L101)):
the literal `n/a` is the empty set, the literal `All Organisms` is the root term `ALL`, and
anything else splits on commas and trims. The encoder is symmetric and joins with `", "`
([#L478-L484](https://github.com/VEuPathDB/web-monorepo/blob/63d1705463d553c0ac19ee577c1b09666597b903/packages/sites/genomics-site/webapp/wdkCustomization/js/client/components/questions/GenesByOrthologPattern.tsx#L478-L484)),
and stores the **highest** node in each state rather than the leaves
([#L510-L533](https://github.com/VEuPathDB/web-monorepo/blob/63d1705463d553c0ac19ee577c1b09666597b903/packages/sites/genomics-site/webapp/wdkCustomization/js/client/components/questions/GenesByOrthologPattern.tsx#L510-L533)),
so an included clade is one term here and many tokens in the pattern.

**The client never reads `profile_pattern` back.** In that file the constant
`PROFILE_PATTERN_PARAM_NAME` appears exactly twice: at its declaration and inside the
write. There is no parser, and on form load the effect at `#L154-L178` overwrites the
parameter with a value regenerated from the two lists.

So the consequence for a client is the opposite of what "for documentation only" suggests.
Write the pattern and not the lists, and the step runs correctly and reopens empty. Write
the lists and not the pattern, and the step reopens correctly and runs on whatever pattern
was there before. Both must be written together, and they are at different granularities on
purpose.

This client writes all three together, and the two lists are the input rather than a
by-product. The parameter sheet gives `included_species` and `excluded_species` the clade
tree as their vocabulary, so the model proposes species and clades by code or by label;
`veupathdb-mcp: src/veupathdb_mcp/catalog/param_phyletic.py:derive_phyletic_overrides`
resolves both proposals
against the tree and returns the two canonical lists beside the pattern derived from them,
and `set_criterion` binds all three. `species_lists` keeps the granularity the reference
client stores - a clade stays one term in the list while its leaves are the tokens in the
pattern - and writes `n/a` for an empty list. Measured on plasmodb.org on 2026-08-17 with
`organism` at *P. falciparum* 3D7, the binding `%hsap:N%pfal:Y%` / `pfal` / `hsap` returns
**3,347** genes, where the published default returns 0. Recorded as
the two lists are the proposal (`pathfinder: docs/knowledge/decisions/phyletic-lists-are-the-proposal.md`).

The editor reads them back the same way. `phyleticProfileLogic.ts:seedTriStates` seeds the
widget's tri-state map from the two lists, resolved against the same clade tree by
`resolveTerms`, and reads `profile_pattern` only when neither list states anything. Seeding
from the pattern instead reopens a step at leaf granularity, so the first click rewrites a
stored clade as its species and the record of the request degrades while the pattern stays
correct. A code both lists claim, or a term the tree does not carry (the reference client's
literal `All Organisms` is one), reopens unconstrained and is named in a notice above the
tree: the widget holds one state per code and has no way to refuse a step that already
exists, and reading the pattern in its place would substitute leaf granularity for the
stated term.

The root is the one selection this path refuses. The reference client decodes `ALL` and the
literal `All Organisms` as the root term, and a pattern over all 818 species exceeds the
parameter's 4000-character cap, so `PhyleticTree` drops the root and a proposal naming it
comes back as an unknown term rather than as a binding.

One further trap sits underneath this, in generic WDK plumbing rather than in the site
model:
[`initialParamDataFromStep`](https://github.com/VEuPathDB/web-monorepo/blob/63d1705463d553c0ac19ee577c1b09666597b903/packages/libs/wdk-client/src/StoreModules/QuestionStoreModule.ts#L1094-L1105)
drops from the seed any parameter named in `validation.errors.byKey`. A step whose
`included_species` is invalid therefore reopens with that parameter's default rather than
its stored value, and the pattern is then regenerated from the reduced set.

### WDK-SITE-007 - A `radio-params` pair is two required parameters ORed by one query, and each half has a declared off value, so each half is a reading of its own

- class: SILENT
- upstream: https://github.com/VEuPathDB/ApiCommonModel/blob/53de242dfce4e2be81ad28ad8a608c87af3e0b7c/Model/lib/wdk/model/questions/queries/geneQueries.xml#L1807-L1814
- anchor: src/veupathdb/wdk/wdk_models.py:properties
- status: PARTIAL by tests/live/test_wdk_rules_live.py::TestWdkSite007TheRadioPairIsPublished::test_wdk_site_007_the_pair_travels_in_the_properties_live

Some searches offer the same criterion twice: once as a vocabulary the user picks
from, once as free text with wildcards. ApiCommonModel declares the pair in a
`radio-params` property list, always with
[the same comment and the typeahead first](https://github.com/VEuPathDB/ApiCommonModel/blob/28af02f5d613ab150f39350e25f462f39d75650c/Model/lib/wdk/model/questions/geneQuestions.xml#L2303-L2307),
and the property is published on the wire: live on plasmodb.org on 2026-08-17,
`GET /record-types/transcript/searches/GenesByGoTerm` carries
`properties["radio-params"] = ["go_typeahead", "go_term"]`, and live on
qa.plasmodb.org on 2026-10-27 `GenesByInterproDomain` carries
`["domain_typeahead", "domain_accession"]`. Four transcript searches declare one at
this sha - `GenesByGoTerm`, `GenesByInterproDomain`, `GenesByEcNumber` and
`GenesByMetabolicPathway` - and other record types declare more. The citations in
this rule are pinned to the current head of each file rather than to the sha the
rules above use, because the line ranges moved between the two.

**The two halves are `OR`, not `AND`.** The `GenesByGoTerm` SQL matches
`go_id IN ($$go_typeahead$$)` **or** the `go_term` wildcard, and
[`GenesByInterproDomain`](https://github.com/VEuPathDB/ApiCommonModel/blob/53de242dfce4e2be81ad28ad8a608c87af3e0b7c/Model/lib/wdk/model/questions/queries/geneQueries.xml#L3049-L3054)
and
[`GenesByEcNumber`](https://github.com/VEuPathDB/ApiCommonModel/blob/53de242dfce4e2be81ad28ad8a608c87af3e0b7c/Model/lib/wdk/model/questions/queries/geneQueries.xml#L879-L885)
are built the same way. So filling both does not narrow the search, which is the
intuition a form suggests. It returns the union, and the extra records are
whatever the free-text half happened to match.

**Each half has an off value, and both are `N/A`.** Both halves are
`allowEmptyValue: false`, and `go_typeahead: "[]"`, `domain_typeahead: "[]"` and
`domain_accession: ""` all come back `Cannot be empty.`.
[`go_term`](https://github.com/VEuPathDB/ApiCommonModel/blob/28af02f5d613ab150f39350e25f462f39d75650c/Model/lib/wdk/model/questions/params/geneParams.xml#L2085-L2089)
and
[`ec_wildcard`](https://github.com/VEuPathDB/ApiCommonModel/blob/28af02f5d613ab150f39350e25f462f39d75650c/Model/lib/wdk/model/questions/params/geneParams.xml#L966-L969)
declare `N/A` as their default, and `N/A` switches `domain_accession` off because it
matches no accession, family or description. The vocabulary halves carry `N/A` as an
entry: the vocabulary queries `GeneVQ.DomainAccession`, `GeneVQ.EcNumberList` and
`GeneVQ.GoTermList` each end with `UNION SELECT 'N/A', 'N/A', 'N/A'`, and the model's
own test values bind `go_typeahead` to `N/A` to run the free text alone. No InterPro
or GO identifier is `N/A`, so that entry matches no gene. Live on qa.plasmodb.org on
2026-10-27, under organism `Plasmodium falciparum 3D7` and `domain_database` INTERPRO,
`domain_typeahead` has 4,718 entries, the last of them `N/A`, and
`domain_typeahead: ["N/A"]` with `domain_accession: "*protein kinase*"` validates
`isValid: true`. `GeneVQ.MetbPathwaysList` has no `N/A` row, and the EC wire was not
measured.

Measured on plasmodb.org on 2026-08-17, organism `Plasmodium falciparum 3D7`,
counts as `totalCount / displayTotalCount`:

| search | values | result |
|---|---|---|
| `GenesByGoTerm` | `go_typeahead: ["GO:0004672"]`, `go_term: N/A` | 106 / 105 |
| `GenesByGoTerm` | the same plus `go_term: *kinase*` | **193 / 192** |
| `GenesByInterproDomain` | `domain_typeahead: ["PF00069 : Pkinase"]`, `domain_accession: N/A` | 82 / 81 |
| `GenesByInterproDomain` | the same plus `domain_accession: *kinase*` | **145 / 144** |
| `GenesByEcNumber` | `ec_number_pattern: 2.7.11.1` (its published default), `ec_wildcard: N/A` | 136 / 133 |
| `GenesByEcNumber` | the same plus `ec_wildcard: *protease*` | **145 / 141** |

The last pair is the sharpest form of the OR: a search that asks only for proteases
still carries 133 protein kinases, and no field of the response says so.

**A vocabulary label names one description of an entry, and the free text reads
all of them.** `GeneVQ.DomainAccession` groups by the accession and its description,
so an InterPro entry has one row per member-signature description, and WDK keeps one
label per term. Live on qa.plasmodb.org on 2026-10-27, under 3D7 and INTERPRO, 1,166
of the 4,717 named entries carry a name of one token past the accession, 321 of them
`-`, and IPR000719 is labelled `IPR000719 : serkin_6`. No label lookup for "protein
kinase" reaches it. The free-text half matches `interpro_desc` over every row.
Anonymous report counts on the same parents, in transcripts:

| values | result |
|---|---|
| `domain_typeahead: ["IPR000719"]`, `domain_accession: N/A` | 98 / 97 |
| `domain_typeahead: ["N/A"]`, `domain_accession: *protein kinase domain*` | 99 / 98, every IPR000719 gene but one |
| `domain_typeahead: ["N/A"]`, `domain_accession: *protein kinase*` | 127 / 126, every IPR000719 gene |

The `GenesByEcNumber` free text lower-cases the value and removes its spaces before it
compares, so a phrase of two words matches no description there.

**So each half is a reading of its own, and never both at once.** A binding by the
vocabulary half sets the free text to `N/A`. A binding by the free text sets the
vocabulary half to `N/A`, and it is offered only when that vocabulary holds `N/A`;
otherwise the vocabulary half cannot be switched off and the free text can only be
ORed in. The two readings are counted apart and shown apart, so a researcher sees the
entry reading and the description reading side by side.

This is `SILENT` because every combination above returns 200 with a plausible count.
`veupathdb-mcp` reads the pairs off the search definition, binds `N/A` into the
free-text half that states nothing, refuses a free-text value beside a vocabulary
value, and offers the two readings of a term apart
(`veupathdb-mcp: docs/knowledge/decisions/a-radio-pair-offers-a-term-as-two-readings.md`).

### WDK-SITE-008 - An OrthoMCL clade row may hold no genome, and a genome is a `Taxons` row, never a childless clade

- class: SILENT
- upstream: https://github.com/VEuPathDB/OrthoMCLModel/blob/fcc9dea1b6839a928832ac92496ffec0f3dbb42d/Model/lib/wdk/OrthoMCL/records/helperRecordQueries.xml#L291-L366
- anchor: src/veupathdb/domain/parameters/phyletic.py:genomes_under
- status: ENFORCED by tests/unit/wdk/test_the_orthomcl_taxonomy.py::test_a_code_counts_the_genomes_the_site_holds_under_it

OrthoMCL's taxonomy is two tables of the `helper` record, and the two queries filter
`apidb.OrthomclClade` differently. `RootTaxons` takes every row with `is_species = 0`
and nothing else
([#L318-L322](https://github.com/VEuPathDB/OrthoMCLModel/blob/fcc9dea1b6839a928832ac92496ffec0f3dbb42d/Model/lib/wdk/OrthoMCL/records/helperRecordQueries.xml#L318-L322)).
`Taxons` keeps a row only when its `core_peripheral` is `C` or `P` and `apidb.organism`
holds an annotated genome under its code
([#L156-L162](https://github.com/VEuPathDB/OrthoMCLModel/blob/fcc9dea1b6839a928832ac92496ffec0f3dbb42d/Model/lib/wdk/OrthoMCL/records/helperRecordQueries.xml#L156-L162)).
So a clade whose genomes all fail that filter is still a `RootTaxons` row, with no
`Taxons` row below it.

Read on qa.orthomcl.org on 2026-10-21 (build 8.2), `RootTaxons` holds 48 rows with the
root `ALL`, and `Taxons` holds 3,496 rows over 857 distinct genome codes. One clade is
empty: `BACI` (Bacillariophyta), under `VIRI`. A tree that takes a node with no children
for a genome counts `BACI` as one, so `VIRI` reads 15, `EUKA` 784 and `ALL` 858. The site
holds 14, 783 and 857.

The kind of a node is the table its row came from. `ortho_taxonomy_of` sets `clade` on
each `TaxonEntry` from that table, and `PhyleticTree.genomes_under` counts only nodes that
are not clades, so an expression's span, a lookup and a census never count an empty
clade. A genomics-site tree carries no such table; `from_vocab` marks a node a clade
when it has children, which is the reference client's own test
([WDK-SITE-005](#wdk-site-005---only-lowercase-leaf-species-codes-appear-in-the-census-a-clade-code-is-case-sensitively-absent)).

### WDK-SITE-009 - An OrthoMCL unit counts only the groups that hold a protein of its codes, so an upper bound never matches absence and `=0` is the only absence

- class: SILENT
- upstream: https://github.com/VEuPathDB/OrthoMCLModel/blob/fcc9dea1b6839a928832ac92496ffec0f3dbb42d/Model/src/main/java/org/orthomcl/service/core/phyletic/ExpressionParamHandler.java#L54-L102
- anchor: src/veupathdb/domain/parameters/phyletic_expression.py:holds_for
- status: ENFORCED by tests/unit/domain/parameters/test_phyletic_expression.py::test_at_most_n_including_none_is_an_or_of_two_and_terms

A unit of `phyletic_expression` is codes joined by `+`, an operator and a count. The SQL
sums one column of `apidb.orthologgrouptaxon` over the rows whose code is in the list:
`number_of_taxa` when the count ends in `T`, `number_of_proteins` when it does not
([#L22-L27](https://github.com/VEuPathDB/OrthoMCLModel/blob/fcc9dea1b6839a928832ac92496ffec0f3dbb42d/Model/src/main/java/org/orthomcl/service/core/phyletic/ExpressionParamHandler.java#L22-L27)).
So a `T` count is the number of genomes of the list that hold at least one protein of the
group, and a bare count is the sum of their proteins. Read on qa.orthomcl.org on
2026-10-21, a group's `TaxonCounts` table holds one row per genome with a protein, and its
`count` column sums to `number_of_members`: one recorded group has 736 rows that sum to
1,068 proteins.

The sum is `GROUP BY group_id`, then compared, so a group with no row for the list is not
in the aggregate at all. Every operator therefore leaves out a group with no protein of
the list. The one exception is `=0`, which the SQL writes as every group `EXCEPT` the
groups whose sum is at least 1
([#L79-L81](https://github.com/VEuPathDB/OrthoMCLModel/blob/fcc9dea1b6839a928832ac92496ffec0f3dbb42d/Model/src/main/java/org/orthomcl/service/core/phyletic/ExpressionParamHandler.java#L79-L81),
[#L94-L95](https://github.com/VEuPathDB/OrthoMCLModel/blob/fcc9dea1b6839a928832ac92496ffec0f3dbb42d/Model/src/main/java/org/orthomcl/service/core/phyletic/ExpressionParamHandler.java#L94-L95)),
so `=0` and `=0T` are the same set. Measured on qa.orthomcl.org on 2026-10-21 (build 8.2),
with L a list of the 15 genomes of one species, g one genome, and P the 19 other genomes of
g's species:

| written form | count | status |
|---|---|---|
| `L<=0T` | 0 | measured |
| `L<1T` | 0 | measured |
| `L=0T` | 811,525 | measured |
| `g>=1T AND P<=17T` | 297 | measured |
| `g>=1T AND P<=17` | 285 | measured: a bare count shares the rule |
| `g>=1T AND P=0T` | 7 | measured, and none of the 7 is among the 297 |
| `g>=1T AND P=0` | 7 | measured |
| `L<=0`, `L<1` | - | refused by extension from `L<=0T`, `L<1T` and `P<=17` |

This is `SILENT` because "at most n" over a list returns 200 with a plausible count that
quietly drops every group the list is absent from. `TaxaCount.holds_for` reads every unit
as false on a group with no protein of its codes, except `=0` and `=0T`, which hold exactly
then. `check_expression` refuses `<=0`, `<=0T`, `<1` and `<1T` and names `L=0T` as the
form of absence; it refuses `>=0`, `L<=NT` and `L<kT` with k above N, over a list of N
genomes, because each holds exactly the groups with a protein of the list. "At most n,
none included" is written `X AND L<=n[T] OR X AND L=0T`
([WDK-SITE-010](#wdk-site-010---orthomcl-drops-the-parentheses-of-an-expression-and-reads-and-before-or)).

The table holds clade rows beside genome rows
([#L18-L21](https://github.com/VEuPathDB/OrthoMCLModel/blob/fcc9dea1b6839a928832ac92496ffec0f3dbb42d/Model/src/main/java/org/orthomcl/service/core/phyletic/ExpressionParamHandler.java#L18-L21)),
and the sum runs over every listed code, so the site's count for a unit that names a genome
twice (directly and through a clade above it, or through two nested clades) is not measured.
A code written twice in one unit is not measured either: the `IN` list reads as a set
([#L69-L76](https://github.com/VEuPathDB/OrthoMCLModel/blob/fcc9dea1b6839a928832ac92496ffec0f3dbb42d/Model/src/main/java/org/orthomcl/service/core/phyletic/ExpressionParamHandler.java#L69-L76)),
but no count shows it. `TaxaCount.repeated` names both forms; `check_expression` refuses
the unit, and `holds_for` refuses to evaluate it rather than guess the site's count.

### WDK-SITE-010 - OrthoMCL drops the parentheses of an expression and reads AND before OR

- class: SILENT
- upstream: https://github.com/VEuPathDB/OrthoMCLModel/blob/fcc9dea1b6839a928832ac92496ffec0f3dbb42d/Model/src/main/java/org/orthomcl/service/core/phyletic/ExpressionParamHandler.java#L54-L66
- anchor: src/veupathdb/domain/parameters/phyletic_expression.py:check_expression
- status: ENFORCED by tests/unit/domain/parameters/test_phyletic_expression.py::test_parentheses_the_site_drops_are_refused_with_its_reading

`ExpressionParser` honours parentheses: it masks each top-level group, splits at the first
`and` or `or`, and parses the two sides
([#L50-L75](https://github.com/VEuPathDB/OrthoMCLModel/blob/fcc9dea1b6839a928832ac92496ffec0f3dbb42d/Model/src/main/java/org/orthomcl/service/core/phyletic/ExpressionParser.java#L50-L75)).
`composeSql` then writes that tree as `left INTERSECT right` for `and` and `left UNION
right` for `or`, with brackets around each unit and none around a boolean node
([#L54-L66](https://github.com/VEuPathDB/OrthoMCLModel/blob/fcc9dea1b6839a928832ac92496ffec0f3dbb42d/Model/src/main/java/org/orthomcl/service/core/phyletic/ExpressionParamHandler.java#L54-L66)).
The database reads the flat chain by its own precedence, where `INTERSECT` binds before
`UNION`. So the parentheses have no effect, and the site reads AND before OR. Measured on
qa.orthomcl.org on 2026-10-21 (build 8.2), with g and P as in
[WDK-SITE-009](#wdk-site-009---an-orthomcl-unit-counts-only-the-groups-that-hold-a-protein-of-its-codes-so-an-upper-bound-never-matches-absence-and-0-is-the-only-absence):

| expression | count | reading |
|---|---|---|
| `P=0T` | 815,449 | |
| `(g>=1T AND P<=17T) OR P=0T` | 815,746 | 297 + 815,449 |
| `P=0T OR (g>=1T AND P<=17T)` | 815,746 | the same; a left-to-right reading gives 297 |
| `g>=1T AND (P<=17T OR P=0T)` | 815,746 | read as `(g>=1T AND P<=17T) OR P=0T`, not as written |

This is `SILENT` because a grouped expression returns 200 with the count of another
question. `PhyleticExpression.parse` reads AND before OR, so an OR of AND terms parses to
one tree with or without parentheses around each term. `PhyleticExpression.site_reading`
parses the expression again with its parentheses dropped, which is the tree the site
answers. `holds_for` evaluates that tree, so a group the site returns meets the expression
however it was grouped. `check_expression` refuses an expression whose two trees differ,
naming the site's reading: a shared condition is repeated in each AND term, so
`A AND (B OR C)` is written `A AND B OR A AND C`. The comparison is by structure, so it
also refuses a regrouping that keeps the meaning.

### WDK-SITE-011 - A clade in `included_species` requires every genome under it, and in `excluded_species` none of them

- class: SILENT
- upstream: https://github.com/VEuPathDB/web-monorepo/blob/016427bac4bc1568af77ca2cf2c80366de9234be/packages/sites/genomics-site/webapp/wdkCustomization/js/client/components/questions/GenesByOrthologPattern.tsx#L424-L445
- anchor: src/veupathdb/domain/parameters/phyletic.py:leaf_states
- status: ENFORCED by tests/unit/domain/parameters/test_phyletic.py::TestLeafStates::test_an_included_clade_requires_each_of_its_leaves

The reference client gives every node under an included or excluded clade the state of the
clade (`ancestorIncluded || includedTerms.has(node.term) ? ['include', true, false]`), then
writes one token per leaf in that state
([#L154-L169](https://github.com/VEuPathDB/web-monorepo/blob/016427bac4bc1568af77ca2cf2c80366de9234be/packages/sites/genomics-site/webapp/wdkCustomization/js/client/components/questions/GenesByOrthologPattern.tsx#L154-L169)).
The query matches the census with one `LIKE`
([geneQueries.xml#L2319](https://github.com/VEuPathDB/ApiCommonModel/blob/7fe774e899d7161a51911ee1c7441a7ebaf4b90b/Model/lib/wdk/model/questions/queries/geneQueries.xml#L2319)),
so the tokens join with AND. An included clade therefore keeps a gene only when its ortholog
group holds a protein of every genome under the clade, and an excluded clade only when the
group holds a protein of none of them. No one pattern states "present in at least one genome of
the clade": that needs one token per genome joined with OR, and `LIKE` has no OR.

Measured on qa.plasmodb.org on 2026-12-05, `organism` at *P. falciparum* 3D7, `FUNG` with 369
genomes under it, gene ids collapsed from the transcript answer:

| binding | genes |
|---|---|
| `FUNG` included (369 `:Y` tokens) | 282 |
| `scer` included | 1,968 |
| `FUNG` excluded (369 `:N` tokens) | 2,632 |
| SignalP-5.0 signal peptide | 649 |
| signal peptide and `FUNG` excluded | 500 |
| signal peptide minus `FUNG` included | 642 |

Every gene of the 282 is in the 1,968, as "every fungal genome" requires. The 142 genes in the
last row and not in the one above it match neither binding, so each sits in a group with a
protein of some fungal genome and not of every one. This is `SILENT` because a reading of an
included clade as "in any genome of it" builds a strategy that returns 200 with a plausible
count that keeps those genes.
