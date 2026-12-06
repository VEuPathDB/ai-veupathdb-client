# Knowledge log

## 2026-12-07 - 0.9.0b36: one step analysis is read with its parameters

- `StrategyAPI.get_step_analysis(step_id, analysis_id)` reads
  `GET /users/{userId}/steps/{stepId}/analyses/{analysisId}` (WDK
  `StepAnalysisInstanceService.getStepAnalysisInstance`) into `WDKStepAnalysisConfig`: the
  analysis name, its stable parameter values under `parameters` and the calculated `status`
  ([endpoint surface](wdk/rest/endpoint-surface.md)). `veupathdb.wdk` publishes
  `WDKStepAnalysisConfig`.

## 2026-12-05 - 0.9.0b34: a phyletic expression reads in taxa, and a clade means every genome

- `summarize_expression(expression, tree)` (`veupathdb.domain.parameters`) gives the short
  reading of a phyletic expression: each unit names its genomes by the one genome, species,
  genus or clade that holds exactly them, `=0T` reads "no genome of X" and `>=nT` over n genomes
  reads "all n genomes of X". `TaxaCount` gains `bound()`, `absence()` and `unit_word()`.
- WDK-SITE-011: a clade in `included_species` requires an ortholog in every genome under it,
  and in `excluded_species` in none; no one pattern states "in at least one genome of a clade".
  Measured on QA PlasmoDB with 3D7: `FUNG` included 282 genes, excluded 2,632
  ([site-model parameters](wdk/rules/site-model-params.md)).
- `veupathdb-py` is 0.9.0b34.

## 2026-12-05 - 0.9.0b33: a step's file has one row per gene, and a record type lists its attributes

- `TemporaryResultsAPI.get_download_url(..., view_filters=...)` takes the view filters a step
  report sends. A temporary result of a step carries no view filters, so
  `representativeTranscriptOnly` goes as the transcript reporter's `applyFilter: true`, and any
  other view filter, or any view filter on a json file, is refused. On QA PlasmoDB a transcript
  step of 479 genes gave 483 rows without it and 479 with it.
- `WDKRecordType.attributes` is a list on every deployment: a record type sent with
  `attributesMap` lists the map's values, and one with neither lists none.
- `veupathdb-py` is 0.9.0b33.

## 2026-12-05 - 0.9.0b32: a download serves the format asked

- `TemporaryResultsAPI.get_download_url` makes csv and tab through the `attributesTabular`
  report (attachment `csv` or `text`), with the step's shown columns, else its search's default
  columns, when none are named; json is the `standard` report. Before, every format was the
  standard report, so a csv download held JSON.
- `veupathdb-py` is 0.9.0b32.

## 2026-12-04 - 0.9.0b31: the shown-name rule is public

- `veupathdb.wdk.shown_name_of(display_name, name)` is the rule `WDKBaseParameter.shown_name`
  reads: the display name without its trailing colons and white space, else the parameter
  name. A host that stored a display name strips it by the same rule.
- `veupathdb-py` is 0.9.0b31.

## 2026-12-04 - 0.9.0b30: a parameter states its shown name

- `WDKBaseParameter.shown_name` is the parameter's display name without the trailing colons
  and white space a site prints after it, such as "Protein Coding Only:" or "Channel :". A
  display name with nothing left gives the parameter name. `display_name` keeps the text the
  site sent.
- `veupathdb-py` is 0.9.0b30.

## 2026-12-01 - 0.9.0b29: a scoped budget starts at the send

- `send_budget(seconds)` bounds every request sent inside its block from the moment it is
  sent, as a call's own `budget_seconds` does; the tightest budget in force bounds the send.
  Time in the turn line, at the host's gate, in the site slots, in the host's strategy line
  and waiting for a write on the same login never counts against it
  (`decisions/a-search-waits-in-line-and-the-host-owns-the-gate.md`).
- `veupathdb-py` is 0.9.0b29.

## 2026-11-30 - 0.9.0b27: a read is answered whatever order the writes came in

- A read sent before a write it followed in its recording takes the first later recording
  of it, so a background job whose read overtakes another task's write no longer misses.
- The EDA study list is answered from any recording of it: a host that holds it for the
  process reads it once, in whichever test comes first.
- A test the recorder drops keeps the reads every test is answered from in the stack
  recording, so a read a process holds is not lost with the test that first sent it.
- `veupathdb-py` is 0.9.0b27.

## 2026-11-30 - 0.9.0b26: a replay is the same in every order

- Replay keys a step id as the request that created it, so a tree whose two identical
  steps finished in the other order is the recorded tree.
- A read every user is answered alike (a definition, a search's context, refresh or
  report, the service root, the `/app` page) is answered from any recording of it when
  the test's own recording lacks it, so a process cache or a background job that sent it
  in another test no longer misses.
- The redactor no longer reads EDA's `actionAuthorization` as a credential, and no longer
  swallows the rest of a body after an `authorization` key whose value is an object.
- `veupathdb-py` is 0.9.0b26.

## 2026-11-30 - 0.9.0b25: the OrthoMCL recordings are release 9

- QA OrthoMCL serves release 9: a core group is `OG9r1_0000001`, a residual group
  `OGR9r1_0518001`, and the taxonomy holds 888 genomes under the same 48 clades, 142 of
  them under `APIC`. The eight OrthoMCL fixtures are recorded again; the taxon counts ask
  `APIC=142T AND APIC=142`, so both of its groups still hold one protein in every
  apicomplexan genome, and the word counts read the group of 142 (`OG9r1_0035286`).
- The other fixtures are recorded again on the QA build 72 sites: the organism trees hold
  the new genomes (*Plasmodium ovale* is two subspecies), the `total_variants` summary
  spans 1 to 4,878 variants over 5,641 records, and the gene with experiments outstanding
  reads 40 of them expired and 1 missing.
- `veupathdb-py` is 0.9.0b25.

## 2026-11-30 - 0.9.0b24: a search list is a definition of the login

- `GET /record-types/{type}/searches` is a definition, kept for an hour under the login
  that asked, and `boolean_search` keeps nothing of its own, so a login that never read
  the list reads it again
  (`decisions/a-turn-reads-once-and-a-definition-is-kept-for-a-time.md`).
- `veupathdb-py` is 0.9.0b24.

## 2026-11-30 - 0.9.0b23: a test is redacted with its own credentials

- A recording proxy redacts each test with the credentials that test carried, and its
  guard still refuses any credential the run has seen, so the cost of a write no longer
  grows with the tests recorded before it
  (`decisions/a-wire-replays-what-wdk-answered.md`).
- `veupathdb-py` is 0.9.0b23.

## 2026-11-29 - 0.9.0b22: each recorded test signs in anew

- A recording proxy signs the test account in at each test's `begin` and returns that
  test's token, so a recording holds what a new login sends
  (`decisions/a-wire-replays-what-wdk-answered.md`).
- Strategist edits no step by hand, so the phyletic rule names no editor copy
  (`wdk/rules/site-model-params.md`).
- A recording holds only the sites' own exchanges: the proxy's control answers and the
  hosts it refuses are never written.
- `veupathdb-py` is 0.9.0b22.

## 2026-11-28 - 0.9.0b21: a recording proxy takes an upstream

- `serve --upstream <proxy URL>` forwards a recording proxy's requests through that HTTP
  proxy; a replaying proxy refuses one (`decisions/a-wire-replays-what-wdk-answered.md`).
- `veupathdb-py` is 0.9.0b21.

## 2026-11-25 - 0.9.0b20: a turn reads once

- A site client keeps each search definition and record type for an hour, and
  `turn_reads()` sends a turn's strategy reads, step reports and search context reads once
  (`decisions/a-turn-reads-once-and-a-definition-is-kept-for-a-time.md`).
- `get_strategy` takes `fresh`, the read before a write. An answer is kept only when it
  parses as its model, one store per process keeps the definitions under a 64 MiB bound
  (least recently used dropped first, byte-identical answers of two logins stored once),
  and an account read waits for a write in flight on the same login.
- `search_definitions_read_once` is deleted.
- `veupathdb-py` is 0.9.0b20.

## 2026-11-24 - 0.9.0b19: the wire replays what WDK answered

- `veupathdb.testing.wire` and the `wire` extra: the recording store, the key, the write epoch
  replay, the redactor and its independent leak guard, the mitmproxy addon (`serve`), and the
  `refresh` and `merge` commands (`decisions/a-wire-replays-what-wdk-answered.md`).
- `changes_user_state` sits beside `runs_a_search` in `wdk/_http.py`, and
  `CURRENT_USER_PATH` is the one place the current-user alias is written.
- `veupathdb-py` is 0.9.0b19.

## 2026-11-24 - 0.9.0b18: the tree tells same-named entries apart

- `read_options` takes `under`, each entry's place in its tree (`vocab_paths`), and
  `same_named_groups` groups only the entries that share a name and a place. The mass-spec
  `female gametocytes` assays under four organisms are four names; the e1 InterPro pair in a
  list is still one.
- `WDKModel` is published on `veupathdb.wdk`.
- `veupathdb-py` is 0.9.0b18.

## 2026-11-24 - 0.9.0b17: one model holds a step's settings

- This release carries the step settings work since 0.9.0b16: `StepSettings` and
  `settings_of`, `filters_to_put` and `departures_from`, filters on the step write, span and
  boolean steps read by WDK's own search and parameters, `filters_wdk_added`, and an
  unstated span field that takes the site's value.
- `veupathdb-py` is 0.9.0b17.

## 2026-11-22 - A step carries what WDK added, and no weight is None

- `StrategyStep` and `StrategyStepNode` carry `filters_wdk_added`, the filters WDK
  added to the step, read back; `None` until read. `flatten_tree` and `rebuild_tree`
  keep it, and `settings_of` leaves it out.
- `StepSettings.filters_wdk_added` is every held filter the plan does not state with
  that value, so a default held under a name the plan states with another value is
  WDK's.
- `StepSettings` reads a weight of 0 as `None`, as the strategy read does.
- `update_step_search_config` takes the step a caller already read (`held=`) and then
  reads nothing, so a filter write costs one read.

## 2026-11-22 - A missing recording names the state QA does not hold

- A test that waits for a cached AI expression summary skips with
  `QA_HOLDS_NO_AI_SUMMARY`, and one that waits for a crashed VDI import with
  `QA_HOLDS_NO_CRASHED_IMPORT`; `NEEDS_QA_RECORDING` is left for a body nobody has recorded
  yet. A `FixtureRequest` carries its own `unrecorded` reason, which `fixtures verify`
  prints for a missing body.

## 2026-11-22 - The boolean search names are published

- `veupathdb.wdk` exports `BOOLEAN_SEARCH_PREFIX` (`boolean_question`),
  `BOOLEAN_OPERATOR_PARAM` (`bq_operator`) and the operand prefixes
  `BOOLEAN_LEFT_OPERAND_PREFIX` and `BOOLEAN_RIGHT_OPERAND_PREFIX` (`bq_left_op`,
  `bq_right_op`). `boolean_search` finds the site's boolean question and its parameters
  by them, and a host that reads a boolean step reads the same names.

## 2026-11-22 - A step write carries its filters

- `create_step`, `create_transform_step` and `create_combined_step` send the filters their
  config states; `CombinedStepSpec` carries `filters`. Before, the two leaf creates rebuilt
  the config without them, and a combine had no way to state them.
- `update_step_search_config` sends exactly the caller's filters when the caller states
  them, otherwise the filters the step holds. It does no merging: a caller computes the
  list with `filters_to_put` ([WDK-STEP-009](wdk/rules/strategies-and-steps.md)). WDK
  adds and resets its always-on filters on every create and PUT whose parameters are
  valid, as [WDK-FILTER-002](wdk/rules/filters.md) states.
- `set_step_filter` reads the step once and writes its whole config back;
  `get_step_filters` and `update_step_filters` are gone.

## 2026-11-22 - One model holds a step's settings

- `StepSettings` holds the eight fields WDK behaviour depends on: search, parameters,
  operator, colocation, filters, weight and the expanded strategy id and name.
  `settings_of` reads them from a step or a node. A combine states no search, so a
  combine WDK names by its boolean question equals one built here.
  `changed` compares each parameter with `same_param_value`, in the kind either side
  states, so a phyletic expression in another writing is no change.
- `filters_to_put` is the one filter rule: a write sends the list WDK holds with the
  plan's changes applied, and keeps every filter WDK added that the plan does not set
  ([WDK-FILTER-002](wdk/rules/filters.md)). `set_step_filter` writes through it.
  `departures_from` reads a step back against the plan by the same rule, and leaves
  the parameters to validation. After a plan removes a filter, it expects the filter
  WDK added on create (`filters_wdk_added`), or none. WDK publishes no always-applied
  default, so the first read back is the only source.
- `ColocationParams.from_wdk_params` reads a span logic step's parameters back; a
  missing key, an unknown value or a value the model refuses (an offset that is not a
  number) is a `DataParsingError` that names it. `span_output` is read through its own
  vocabulary, `a` and `b`: the `none` the site's form starts on is refused by the span
  plugin and is refused here by name ([WDK-STEP-010](wdk/rules/strategies-and-steps.md)).

## 2026-11-23 - 0.9.0b16: entries that share a name are one name

- `same_named_groups` groups the entries whose names past their accessions
  (`name_past_accession`) fold equal. `match_exact_option`, and with it `exact_entry` and
  `exact_or_candidates`, names none of them for that shared name, so "female gametocytes" on
  the mass-spec assays of three organisms is a candidate list, not the first organism's entry.
  A term or an accession still names its entry.
- `VocabLookup.same_named` lists those groups among the entries a lookup kept, such as
  IPR050205 and IPR050236, both "SERINE/THREONINE-PROTEIN KINASE".
- `veupathdb-py` is 0.9.0b16.

## 2026-11-23 - 0.9.0b15: a phyletic refusal names no host tool

- A phyletic refusal states where the codes come from (the clade and genome codes the phyletic
  tree carries, such as 'pfal' or 'hsap') and names no tool, because the client cannot know
  which tools its host holds.
- `veupathdb-py` is 0.9.0b15.

## 2026-11-23 - 0.9.0b14: a refusal names every problem once

- This release carries the refusal work since 0.9.0b13: a read names every miss once, a
  mixed refusal keeps its entry rows in call order, a per-parameter row carries its detail,
  and a page in place of JSON is a typed WDK error.
- `veupathdb-py` is 0.9.0b14.

## 2026-11-22 - A page in place of JSON is a typed WDK error

- A 2xx service answer whose body is not JSON (a login page) raises `WDKError` (502) that
  names the method, the URL without its query, the status and the content type, never the
  body; it carries no cause, so no handler logs the page.
- A redirect from a service call to another host (a pre-release gate sending every request to
  the login page) is refused before the page is read: the client's response hook raises
  `WDKError` naming the URL, the status and the target host. A redirect on the site's own
  host is still followed.

## 2026-11-22 - A per-parameter row carries its detail

- `param_message_rows` writes `detail` beside `messages`: the messages as one line. Every
  refusal row this library writes now holds `param` and `detail`.

## 2026-11-22 - Every refusal row has one shape

- A `StatedValuesError` row holds `param`, `detail` and `value`, and the row of an entry fault
  is the row `VocabularyEntryError` writes (`entry_row`), with its `candidates`, so a reader
  orders the candidates of a mixed refusal as it orders an entry refusal
  ([WDK-PARAM-017](wdk/rules/parameters-and-vocabularies.md)).

## 2026-11-22 - A refusal names every parameter's fault once

- `read_stated_values` reads every shape, then names the entries of every parameter whose
  shape read, and raises once with both kinds of fault
  ([WDK-PARAM-017](wdk/rules/parameters-and-vocabularies.md)).
- `ParameterCanonicalizer.canonicalize` reads every parameter and raises one refusal for
  the call: one `VocabularyEntryError` when every fault is an entry, else `joined_refusal` of
  every parameter's refusal with each parameter's rows at its place in the call; an entry row
  keeps its value and candidates
  ([WDK-PARAM-020](wdk/rules/parameters-and-vocabularies.md)).
- A refusal's detail has one line per problem, `StatedValuesError` included, and every row
  holds `param` and its line as `detail`.

## 2026-11-22 - Each kind reads as WDK reads it

- A number or range end must be finite, a multi-pick holds each term once (a repeat is dropped, as WDK's `LinkedHashSet` does), and a step input
  is the step id WDK parses (`01` is step 1). The equality tests read each kind with an
  oracle of WDK's own rule, and fail on six mutations of the kinds (a trimmed string, a
  case-folded pick, the first term of a held array, an unordered range, a date range by
  one end, a step id stripped of zeros).
- `veupathdb-py` is 0.9.0b13.

## 2026-11-22 - Equality is on the value types

- Each value kind derives from `KindValue` and defines `==` and its hash by its identity in
  its own kind, and reads its own wire (`from_wire`). A held value meets a typed value in
  the typed value's kind and has no hash. `same_value`, `same_as_wire`, `param_value_key`,
  `same_param_values`, `changed_param_names`, `declared_kind` and `from_wire_as` are gone;
  `same_param_value(name, kind, ...)` stays for two held values or the phyletic expression.
- The wire-text gate reads only text: wire calls, `str()`, `model_dump()`, sets, counts and
  locals of wires, `.get` on a wire map, and membership of a wire.

## 2026-11-22 - A gate keeps the one equality

- `python -m veupathdb.devtools.param_equality <roots> --allow <file>` fails on a comparison
  of parameter values outside `value_equality.py` and `values.py`: `==` or `!=` on
  `to_wire()`, `json.dumps()` or `encode_wdk_params()` text, on a parameter map or one of its
  entries, or on a value constructor. Each repository lists its allowed text comparisons by
  `path:scope`, and an allowance that compares nothing fails too. This repository allows
  `filter_clause._sent_as`, which picks a member's spelling. `ClauseKey` is no longer
  exported.

## 2026-11-22 - A value is compared by what WDK reads

- `same_value` compares two values of one parameter as WDK reads them: a multi-pick as its
  set of terms, a filter as its set of clauses
  ([WDK-PARAM-021](wdk/rules/parameters-and-vocabularies.md)). `same_param_value`,
  `same_as_wire` and `param_value_key` are the same rule with the parameter's name (an
  expression compares as parsed), against a wire, and as a hashable key. A value is read in
  the parameter's declared kind, and equality is equality of keys. `same_param_values` and
  `changed_param_names` compare two maps of values.
- `from_wire` reads a single pick's internal stable value, a JSON array of at most one term
  (`AbstractEnumParam.standardizeStableValue`), as the term its external form names.

## 2026-11-22 - A value given back is the held value, and no filter goes out as WDK spells it

- `restates` is the one test a reader with held values applies: a value given back in its
  stated form, or a kept value given back as its marked text or its wire, is the held value.
- A filter with no clauses goes out as `{"filters":[]}` (`NO_FILTERS_WIRE`), the text
  `FilterParamNew.getNoFiltersValue` writes and `replaceSql` compares for
  `filters_present` ([WDK-PARAM-017](wdk/rules/parameters-and-vocabularies.md)).
- The property test covers required numbers, multi-picks and filters, and tree
  vocabularies.

## 2026-11-22 - A filter with no clauses is stated as []

- A `filter` parameter reads `[]` as `{"filters": []}`, the value `FilterParamNew` defaults
  to, and `stated_form` states a filter with no clauses as `[]` instead of keeping its
  wire ([WDK-PARAM-017](wdk/rules/parameters-and-vocabularies.md)). The refusal of a filter
  statement names the clause list and `[]` for no filter.
- `restates` tells a stated value that gives back a held one, a kept value's marked text
  and wire included, so the caller keeps what is held.
- A test generates a value of every kind and reads its shown form back to the same wire.

## 2026-11-22 - pyright reads the tests

- The pyright gate in CI and pre-commit is `uv run pyright src tests`, and `pyright` is in
  the dev group. A test builds a model by its field names, and a test of a refused
  value passes it through `model_validate`.

## 2026-11-22 - The organism parameter is the one that highlights reference organisms

- `WDKBaseParameter.is_organism` is true only when the parameter's `organismProperties`
  list holds `highlightReferenceOrganisms`. `ms_assay` (`GenesByMassSpec`) and
  `ptm_assay` (`GenesByPTM`) carry the list without it: their leaves are samples under
  organism branches, and a selected sample is no longer read as an organism.
- `search_genes_by_mass_spec` is recorded from plasmodb QA for WDK-PARAM-013.
- `organismsWithAlphafold` (`GenesWithAlphafold`) is an organism parameter without the
  value; `is_organism` is false for it, and a reader with the site's organism list takes
  it by its leaves (WDK-PARAM-013).
- `veupathdb-py` is 0.9.0b12.

## 2026-11-22 - A stated pick is read by the one exact step

- `read_stated_values` and `read_stated` read a pick's shape first, then name every term
  through `entries_or_refusal`: `snp_class: "missense"` reads as `Missense`, and a term
  no entry names is refused with `VocabularyEntryError` and its ranked candidates. The
  stated schema still lists the terms of a short flat vocabulary as an `enum`, and no
  longer decides membership itself. Every shape fault of a call is one
  `StatedValuesError`, raised before any term is named.
- `exact_entry` is the exact step alone; `exact_or_candidates` and `PhyleticTree.resolve_terms`
  read it. `entries_or_refusal` is the bind-or-refuse step the stated reader and the
  canonicalizer share ([WDK-PARAM-020](wdk/rules/parameters-and-vocabularies.md)).
- `veupathdb-py` is 0.9.0b11.

## 2026-11-22 - A shown value is a value the reader reads back

- [WDK-PARAM-017](wdk/rules/parameters-and-vocabularies.md) records `stated_form`, the
  inverse of the stated reader: a value is shown in the form `read_stated` reads back to the
  same wire, and a value with no such form is a `KeptValue` that carries its wire.
- The refusal of a filter statement says it takes a non-empty list.
- A number member of a filter facet is matched as a number and sent in its member's own
  form, because WDK compares the raw JSON text with the published values.
- An `isNumber` text is read as `StringParam` reads it and sent as written, `1e-5` included.
- `shown_stated` and `shown_stated_text` render a value for the agent: the stated form, or one
  marked text for a kept value. A number member whose text no JSON number writes again is
  sent as its published text, and number text takes ASCII digits only.

## 2026-11-22 - One rule names a vocabulary entry

- [WDK-PARAM-020](wdk/rules/parameters-and-vocabularies.md) records that WDK compares a
  vocabulary term exactly, so a stated text names a term by the one exact step
  (`match_exact_option`, then numeric equivalence) and is otherwise refused with the
  ranked candidates.
- The vocabulary lookup (`read_options`) lives in `veupathdb.domain.parameters`.
  `rank_entries` ranks the lexical entries first, then the spelling neighbours, unique by
  value; `exact_or_candidates` gives a `Resolution`.
- `ParameterCanonicalizer.canonicalize` resolves every pick with `exact_or_candidates` and
  refuses with `VocabularyEntryError`, which holds each parameter with its `Resolution`
  and carries the candidates in `errors`. Every unnamed pick of a parameter is one fault
  of that parameter's refusal. The substring suggestions, the tool text, the fixed example and
  `validOptions` are gone with `match_vocab_value`.
- `PhyleticTree.resolve_terms` reads an exact code, else the same exact step, so spacing
  and case no longer separate a label from its code.
- `nearest_entries` and `MAX_NEAREST_ENTRIES` are removed. veupathdb-mcp and Strategist
  import the lookup, the ranking and the refusal from `veupathdb.domain.parameters`.
- `veupathdb-py` is 0.9.0b10.

## 2026-11-22 - A recording is read by the address it called

- `check-test-sites.mjs` reads a recording in the fixture store by its `provenance` and
  not its `body`, so a production link in WDK's own text passes and a production
  address a recorder called is still refused
  ([decision](decisions/tests-run-against-qa-and-a-deployment-names-its-sites.md)).

## 2026-11-22 - An empty value is read as its parameter allows it

- [WDK-PARAM-019](wdk/rules/parameters-and-vocabularies.md) records that an empty value is
  valid exactly where `allowEmptyValue` is true, for every kind. `read_stated` reads `""`
  (and `[]` for a multi-pick) as the kind's empty value there and refuses it elsewhere.
- An `input-dataset` and a `timestamp` value may hold `""`, WDK's empty stable value.
- A filter facet shows `range` only when a read filled it.
- Every kind has one empty value (`empty_value`); a number, a date and both ranges hold it
  as no value, a single pick as `""`. `accepts_empty` is the one predicate for the reader
  and `required`. A multi-pick reads `minSelectedCount` and `maxSelectedCount`.
- A filter's empty value goes out as `""`; `{"filters": []}` stays the value with no
  clauses. The canonicalizer refuses an empty value its parameter does not accept, in
  the reader's words.
- `ParameterCanonicalizer.held` reads what WDK holds and never refuses or canonicalizes
  it; `empty_refusal` is the one text the reader and the canonicalizer refuse an empty
  value with.
- `HeldValue` is a kind of `ParamValue`: a wire form no kind reads, or the value of a name
  with no spec, kept in the step's one parameter map and sent back verbatim. The write
  entry passes it through, no stated reader offers it, `value_kind` gives it no kind, and
  `from_wire_as` reads a wire in a value's own kind.
- A step write (`create_step`, `create_transform_step`, `update_step_search_config`)
  sends its parameters as given, apart from the input-step wiring WDK requires.
  Leaf expansion and the census pattern's sort and clade expansion are canonicalization:
  `ParameterCanonicalizer` expands leaves when a value is stated, and
  `canonical_census_pattern` (replacing `sort_profile_pattern` and
  `_expand_profile_pattern_groups`) is called where a pattern is stated.
- `leaf_terms` is the one implementation of WDK-VOCAB-002: the canonicalizer calls it, and
  `wdk/tree_leaves.py`, `expand_tree_params_to_leaves` and the send-time expansion of
  `run_search_report` and `run_search_column_report` are gone; a report sends its
  parameters as given.
- `veupathdb-py` is 0.9.0b9.

## 2026-11-21 - A filter is read as stated clauses

- A `filter` parameter reads a stated value as `FilterProposals`, a non-empty list of
  `{field, value, includeUnknown}`. Its stated schema names every facet by term and by
  display in the `enum` of `field`, inline with no `$defs`. The shorthand is refused with
  the clause form as its example.
- [WDK-PARAM-017](wdk/rules/parameters-and-vocabularies.md) records that a value is read
  by its parameter's kind, and
  [WDK-PARAM-018](wdk/rules/parameters-and-vocabularies.md) that a clause takes `type`
  and `isRange` from its facet and a range facet's bounds come only from its term
  summary.
- WDK-PARAM-006, -012 and -014 are anchored to `ISODate`, `FilterClause` and
  `FacetRange`; WDK-PARAM-012 is anchored in this client and no longer in the tool
  server. WDK-PARAM-007 is enforced: a stated `10,000` is refused.
- [Filters](wdk/model/filters.md) records that `minSelectedCount` on a filter parameter is
  checked only by `wdk-client`, against `nativeFiltered` of `summary-counts`.
- `veupathdb-py` is 0.9.0b8.

## 2026-11-21 - A value is read by its parameter

- Each parameter reads what a caller states in the native shape of its kind:
  `read_stated`, `stated_schema` and `stated_example` share one adapter per parameter.
  A refusal names the shape and an example, and `read_stated_values` gathers every fault
  of a search into one `StatedValuesError`.
- A date and both bounds of a date-range are `ISODate`, the `ISO_LOCAL_DATE` form
  [WDK-PARAM-006](wdk/rules/parameters-and-vocabularies.md) reads, so `20200101` and
  `2020-W01-1` are refused here.
- A number goes out as its shortest decimal, never an exponent. An `input-dataset` id is a
  positive integer and an `input-step` id is empty or digits
  ([WDK-PARAM-009](wdk/rules/parameters-and-vocabularies.md)).
- `param_value_from_raw`, `coerce_param_value`, `coerce_context_values`, `from_decoded`
  and `decode_single_value` are gone; the canonicalizer takes typed values and refuses a
  value of another kind.

## 2026-11-21 - A parameter states who sets it

- A parameter is `site_set` when it is hidden or read-only, and `bindable` otherwise.
  [WDK-PARAM-015](wdk/rules/parameters-and-vocabularies.md) records that `isReadOnly` is
  presentation only, and [WDK-PARAM-011](wdk/rules/parameters-and-vocabularies.md) that a
  run fills nothing, so the client fills a site-set required parameter from its default.
- [WDK-PARAM-016](wdk/rules/parameters-and-vocabularies.md) records that a site-set
  dependent's value follows its parents: on qa.plasmodb.org `eda_sample_table_suffix` is
  `sba1cd4a562_sample` under P. vivax P01 and `s3be28bbe14_sample` in the published view.
- `ParamGraph` names each parameter's wire parents and stated parents
  ([dependent parameters](wdk/model/dependent-params-and-vocabularies.md)) and replaces
  `topological_fill_order`.

## 2026-11-21 - A step's weights are counted by their histogram

- `get_step_histogram` reads a column's `histogram` reporter with the step's view filters,
  [WDK-ANS-012](wdk/rules/searches-and-answers.md).
- The VDI recording `datasets_owned` is recorded again from the test account's uploads,
  which now carry `strategist` names.

## 2026-11-12 - A combine reads both of its inputs

- `extract_output_organisms` folds the scope of a combine over both inputs by its
  operator, and takes `leaf_organisms`, the organisms of a leaf whose search marks no
  organism parameter, by step id. An `INTERSECT` holds the union of both scopes. See
  [the decision](decisions/a-combine-scope-folds-both-inputs.md).

## 2026-11-10 - A new analysis names its versions

- `EdaNewAnalysis` writes `studyVersion` and `apiVersion` as empty strings, as the EDA
  library's `makeNewAnalysis` does. The site's subset form type-checks the
  `eda_analysis_spec` it revises against `NewAnalysis`, which requires both, and opens an
  empty analysis for a value without them.

## 2026-11-10 - A link names the page it shows

- [Web app links](wdk/rest/web-app-links.md) records the web app routes the client reads a
  link by, and that a link under no configured site's app root names nothing.
- `WDKRecordType.tables` carries each table of an expanded record type and its columns.

## 2026-10-31 - A phyletic set is described once

- `PhyleticExpression.describe` names a set's genome and species breakdown on the first
  unit over it only. A later unit over the same genomes, under the same codes or other
  codes that cover them, reads without the breakdown, so "APIC>=139T AND APIC=139" names
  the 139 genomes of 74 species once.
## 2026-10-31 - A request on a strategy waits in the host's line

- [WDK-STRAT-008](wdk/rules/strategies-and-steps.md) records that WDK saves a strategy on
  every read, `PATCH` and `DELETE`, with no version check, so a read beside a
  `PUT .../step-tree` can restore the old tree. Every request the client sends on one
  strategy passes `strategy_gate()` with the site and the strategy id; a host installs its
  line with `use_strategy_gate`. See
  [the decision](decisions/a-strategy-request-waits-in-the-hosts-strategy-line.md).

## 2026-10-30 - An update sends the strategy's description

- 0.1.0b26: `StrategyAPI.update_strategy` takes a keyword `description`. It goes in the
  same `PATCH /users/{userId}/strategies/{strategyId}` body as the name, under the key
  `StrategyService.applyStrategyChange` reads. A `None` description is not sent, so WDK
  keeps the one it holds; an empty string clears it. A host could set a description only
  when it created a strategy before this release.

## 2026-10-27 - Each half of a radio pair is a reading of its own

- 0.1.0b25: [WDK-SITE-007](wdk/rules/site-model-params.md) records that the vocabulary
  half of a `radio-params` pair has a declared off entry, `N/A`, from the `UNION SELECT
  'N/A'` row of its vocabulary query, so the free text runs alone; that an accession
  label names one member description, 1,166 of 4,717 InterPro entries under 3D7 with a
  one-token name and IPR000719 labelled `serkin_6`; and the measured counts of the two
  readings. The free text is offered as its own reading and never ORed with a
  vocabulary value. No code changes.

## 2026-10-24 - A column names its data type, and a failed column report raises

- 0.1.0b24, **breaking for hosts**: `StrategyAPI.get_column_distribution` raises where it
  returned an empty `WDKColumnDistribution`. A refusal raises the `WDKError` with the
  status the site sent, and a body that does not parse raises `DataParsingError`, as
  `run_search_column_report` does; an empty histogram now means a step of 0 records and
  nothing else. A host that read the empty result as "this column has no report here"
  catches the error instead. It takes `budget_seconds`, as the search form does. See
  [WDK-FILTER-006](wdk/rules/filters.md).
- **Breaking for hosts**: `WDKAttributeField.column_data_type` reads `columnDataType`,
  `Literal["STRING", "NUMBER", "DATE", "OTHER"]`, and it is required. WDK writes it on
  every expanded attribute and every recorded attribute carries it, so a host that builds
  a `WDKAttributeField`, a `WDKSearch` with `dynamic_attributes` or a `WDKRecordType` with
  `attributes` from a hand-written body adds the key. See
  [searches and record classes](wdk/model/searches-and-record-classes.md).
- `WDKHistogramStatistics.subset_min`, `subset_max` and `subset_mean` are
  `float | str | None`: a `DATE` column's statistics are date strings, and the parse
  refused them.

## 2026-10-23 - A long phyletic expression is read in linear time

- 0.1.0b23: `PhyleticExpression.parse` reads its tokens by position, so a parse is linear
  in its units; it sliced the token list once per unit. `units()` walks a stack, for the
  same reason. `check_expression`, `describe` and `holds_for` walk the tree once per call
  and read every unit against that one index of labels, genomes per code and species per
  genome, where each unit walked the tree again and rebuilt the label map. On the
  recorded OrthoMCL taxonomy a 10,000-unit expression now parses, checks and reads in
  about 0.2 s for a two-genome ladder and 0.35 s for units over every code (it took
  9.7 s), and twice the units take under three times as long
  (`tests/unit/domain/parameters/test_phyletic_expression_cost.py`, which asserts the
  scaling, not a wall-clock bound).
  Readings, refusals and verdicts are unchanged: `TaxaCount.describe`,
  `TaxaCount.repeated`, and both `holds_for` keep their signatures.
- `PHYLETIC_ROOT_CODE` (`ALL`, the whole tree) is on the `veupathdb.domain.parameters`
  surface, so a host names every genome without importing the module that declares it.

## 2026-10-23 - A write that adds to a user's account is sent once

- 0.1.0b22: `StrategyAPI.create_dataset` (`POST /users/{id}/datasets`),
  `StrategyAPI.get_duplicated_step_tree` (`POST /users/{id}/strategies/{id}/duplicated-step-tree`,
  which adds a copy of each step) and `create_step_analysis`
  (`POST /users/{id}/steps/{id}/analyses`) post with `idempotent=False`, so a proxy 502,
  a timeout or a refused connection is not retried into a second object. WDK has no call
  that deletes a dataset. The step and strategy creates already did so. A test sends each
  of the three against a transport that answers 502 and counts one request
  (`tests/unit/wdk/test_http.py`, `TestAnAccountWriteIsSentOnce`). The other POSTs stay
  retried or were already single: `/login` and `/temporary-results` add nothing to the
  account, and a search report is sent once already.
- `StrategyAPI.delete_strategy` reads a 404 as a strategy already gone, as `delete_step`
  does, so a retried delete whose first try went through does not raise.

## 2026-10-23 - The strict type check covers every test file

- The mypy gate in CI and pre-commit is `uv run mypy --strict src tests`, in place of
  `src` and a list of seven test files. `[tool.mypy]` no longer excludes `tests/`, and
  reads `mypy_path = ["src", "."]` with `explicit_package_bases`, the roots pytest
  imports from, so two test files of one name in two directories are two modules. The
  131 errors the wider run found were in the tests: the live lane reads WDK bodies
  through typed models in `tests/live/_bodies.py`, and the unit tests annotate their
  `TypeAdapter`s and narrow the JSON they index. No source changed, and the hermetic
  suite runs the same tests with the same outcomes.

## 2026-10-22 - A bigWig file's total summary is read with its header

- 0.1.0b21: `BigWigReader.summary()` returns the file's total summary as a frozen
  `BigWigSummary` (`bases_covered`, `min_value`, `max_value`, `sum_data`, `sum_squares`,
  and `mean_depth`, `sum_data / bases_covered` or 0.0), or `None` when the header's
  `totalSummaryOffset` is 0. The header read widens from bytes `0-303` to `0-343`, so a
  summary after 10 or fewer zoom headers arrives in that one read; a summary past it takes
  one more 40-byte read. `summary()` and `depth` share the header read. The read counts
  of `depth` are unchanged. A `totalSummaryOffset` above 0 and inside the header and zoom
  headers raises `TrackReadError`. The recorded AGAP003685 header read is now bytes
  `0-343`, read again on QA VectorBase, so its summary decodes from the recording; the
  recorder names read 1 "the header, zoom headers and total summary". See
  [the JBrowse surface](wdk/rest/jbrowse-surface.md).

## 2026-10-22 - A tabix read is counted before it is sent, and an unlisted search has no class

- 0.1.0b20: `TabixReader.chunk_group_count(track, seqid, start, end)` returns the number
  of ranged reads `lines` sends for that region, read from the index alone, so a caller
  bounds its store reads without reading the track's private chunk functions. See
  [the JBrowse surface](wdk/rest/jbrowse-surface.md).
- `record_class_of(step_id, steps)` returns `str | None` and takes no `fallback`. A search
  or a transform whose `record_class` is unset reads `None`, never the class of its input;
  only a combine reads its class off its inputs, a WDK-named combine and a combine left
  with one input included. See [WDK-STRAT-004](wdk/rules/strategies-and-steps.md).

## 2026-10-22 - A bigWig track is read within bounds, and every JBrowse read is observed

- 0.1.0b19: `BigWigReader(client, data_path).depth(seqid, start, end)` reads per-base
  RNA-seq depth over one region of a bigWig through the store: the header and the
  chromosome tree once per reader, the R-tree root once, one read per level below it and
  one per data block. `BIGWIG_MAX_REGION` (200,000 bases), `BIGWIG_MAX_RTREE_DEPTH` (4),
  `BIGWIG_MAX_BLOCKS` (2), `BIGWIG_MAX_CHROM_TREE_BYTES` (1 MiB), `BIGWIG_MAX_BLOCK_BYTES`
  (256 KiB), `BIGWIG_MAX_ZOOM_LEVELS` (10), `BIGWIG_MAX_NODE_ITEMS` (256) and
  `BIGWIG_BYTE_ORDER` (little-endian) refuse a read past them with `TrackReadError`
  before it is sent. `TrackConfig.url_templates` reads a
  `MultiBigWig` track's `urlTemplates` as `SubTrack(url, name)`, `TrackConfig.subtracks()`
  is that list or the one `urlTemplate`, and `JBrowseClient.coverage_tracks(abbrev)` keeps
  the `rnaseq` tracks whose store class ends in `BigWig`. `Observer.on_jbrowse_request`
  receives each JBrowse HTTP request with `site_host`, `kind` (`store`, `track_list`) and
  `status`, `none` for a request that gets no answer; `OpenTelemetryObserver` records it as
  `veupathdb.jbrowse.request_duration`. The mypy gate now covers the six test files that
  install an observer, so a new `Observer` member fails a test observer that lacks it.
  `jbrowse_capture coverage` stops at its budget of 9 requests and records the agamPEST
  `rnaseq` track list and the six ranges one `depth` call over `AGAP003685` reads on QA
  VectorBase. See [the JBrowse surface](wdk/rest/jbrowse-surface.md).

## 2026-10-21 - An OrthoMCL expression is evaluated on one group, as the site reads it

- 0.1.0b18: `PhyleticExpression.site_reading()` is the expression as the site reads it,
  parentheses dropped and AND before OR ([WDK-SITE-010](wdk/rules/site-model-params.md)).
  `PhyleticExpression.holds_for(proteins, tree)` evaluates that reading on one group's
  genome-to-protein counts (`TaxonCounts`): a `T` count counts the genomes that hold a
  protein, a bare count sums their proteins, and every unit is false on a group with no
  protein of its codes except `=0`/`=0T` ([WDK-SITE-009](wdk/rules/site-model-params.md)).
  `PhyleticExpression.parse` reads AND before OR and no longer refuses the two side by
  side. `check_expression` refuses an expression whose site reading differs from its
  written grouping, a unit that names a code or a genome twice (which `holds_for` also
  refuses), `<=0`, `<=0T`, `<1` and `<1T` with `L=0T` as the form of absence, and a unit
  that states nothing beyond presence. The recorded groups are the
  `orthomcl_group_taxon_counts` fixture and four sampled answers, `orthomcl_groups_*` and
  `orthomcl_group_with_equal_proteins_in_two_genomes`.

## 2026-10-21 - A step's column is counted with its word-cloud reporter

- 0.1.0b18: `get_step_word_counts` reads the counts of one column over a step's records
  through the column's `wordCloud` attribute reporter, which answers on any step, a
  transform included. The reporter counts words after three merges (the split into
  pieces, the case fold, the plural fold), so its counts are record counts only on a
  column whose every value is one token that no merge changes; a matching sum is
  necessary, not sufficient. `WDKWordCounts` refuses the reporter's 10,000-word cap
  answer, and `record_counts` refuses a sum that differs from the step's size. See
  [WDK-ANS-011](wdk/rules/searches-and-answers.md).

## 2026-10-21 - A genome is a Taxons row, and an OrthoMCL clade can hold none

- 0.1.0b18: `TaxonEntry` and `PhyleticNode` carry `clade`. `ortho_taxonomy_of` sets it
  from the table a row came from (`RootTaxons` a clade, `Taxons` a genome), and
  `from_vocab` marks a node with children a clade. `PhyleticTree.species_under` is now
  `genomes_under` and counts only genomes, so the empty clade `BACI` counts 0 and `VIRI`,
  `EUKA` and `ALL` read 14, 783 and 857; `leaf_states` pushes a selection to genomes the
  same way. `species_of` reads a genome's species as the first two words of its label,
  after a leading `Candidatus`, and the first three when the second is `sp.`, `cf.` or
  `aff.`; `SpeciesGroup` and `PhyleticTree.species_groups` group genomes by it.
  `PhyleticExpression.describe` says genome and protein, and names how many genomes and
  species a unit spans. The recorded taxonomy is the `orthomcl_taxonomy` fixture. See
  [WDK-SITE-008](wdk/rules/site-model-params.md).

## 2026-10-21 - The JBrowse reader reads a tabix track by range

- 0.1.0b17: `TabixReader` reads the lines of a bgzipped, tabix-indexed track that overlap
  a genome region, through one ranged read of the store, and `parse_gff_line` types each
  line. `JBrowseClient.junction_tracks` lists an organism's RNA-seq junction tracks, and a
  track reads its index path from `tbiUrlTemplate` or beside its data. A block cut short,
  a block that fails its checksum and an index that is not a generic tabix index raise
  `TrackReadError`. A sequence the index does not name raises `SequenceNotIndexedError`
  (HTTP 404, "Sequence not in the track index", since the track itself reads),
  and an indexed sequence with no feature in the window returns no line. A chunk starts
  no earlier than the linear index offset, and chunks more than one read apart take
  separate reads. GFF3 attribute values are tuples split on `,`.
  `jbrowse_capture junctions` records the P. cynomolgi M junction track
  list, its index and the blocks of `PcyM_07:1380000-1384000`. See
  [the JBrowse surface](wdk/rest/jbrowse-surface.md).

## 2026-10-21 - A refused JBrowse answer is closed unread

- 0.1.0b17: `JBrowseClient` sends each read as a stream and checks the status before it
  reads the body. A 401, a status that is not a success, and a 200 to a ranged read are
  closed without reading their body, so the client does not download the whole file
  from a store that ignores the range. See [the JBrowse surface](wdk/rest/jbrowse-surface.md).

## 2026-10-21 - The JBrowse reader reads a genome window

- 0.1.0b16: `veupathdb.jbrowse` reads a site's JBrowse track list and its store, and
  `GenomeReader` reads a window of genome sequence through the FASTA index under the
  track list's data prefix. A ranged read must answer 206, and a refusal is a 502 that
  carries the site's status. See [the JBrowse surface](wdk/rest/jbrowse-surface.md).

## 2026-10-19 - A scope reads each search definition once

- 0.1.0b15: `search_definitions_read_once` keeps the search definitions read inside it,
  keyed by site, login token, record type, search and the expand flag, and drops them when
  it ends. A definition is built for the user who asks and a vocabulary may list that
  user's own data (WDK-VOCAB-008), so nothing is kept across logins or past the scope. A
  step write inside one reads its search once, where it read it twice; the strategy API no
  longer keeps input-param names of its own.

## 2026-10-18 - The site client keeps the user id and the boolean search

- 0.1.0b14: `resolve_wdk_user_id` reads `GET /users/current` once per login token and the
  site client keeps the id (`HTTPClient.remembered_user_id`, keyed by a hash of the token),
  and `SearchEndpoints.boolean_search` reads a record type's boolean search and its operand
  names once per site client. A host that builds a strategy API per call no longer reads
  them again on every step.

## 2026-10-18 - The recorded stores are QA recordings

The WDK, EDA and VDI stores under `veupathdb.testing.fixtures` are recorded from the QA
sites, one request at a time, under a registered account, and the production backup is
deleted. QA matches production on the site-search stream (352 records), the two genome
lists (64 and 16, three GiardiaDB identifiers over 50 characters) and the refused upload.
The service roots drop their sign-in links, which name the shared production sign-in host.
Two states have no recording: a cached AI expression summary, which only the site's own
summary job makes, and a crashed VDI import. QA passes `import_complete_data_absent` in
under a second, so a test takes the `data` axis out of the recorded `data_running` body
instead. `wdk_record` keeps a JSON list answer as JSON. A first EDA capture into an empty
store starts its provenance file instead of failing.

## 2026-10-16 - A search's column is counted by value

`run_search_column_report` counts a search's records by each value of one column with the
site's `byValue` column reporter, and creates no step; the search config's `columnFilters`
apply first. `WDKAttributeField.tools` names the column reporters and filters the site
offers on an attribute.

## 2026-10-16 - A site-search query is six words at most

The site-search service refuses a query of more than six words with a 400
(`SearchRequest.MAX_TERMS_IN_QUERY` in VEuPathDB/SiteSearchService). `SiteSearchClient` sends
at most six: it drops filler words from the end first, then keeps the first six words. Both the
paged and the streamed form send the fitted text.

## 2026-10-15 - A cleaned value keeps its lines and no indent

`strip_html_tags` joins the words of each line with one space and drops blank lines, so
OrthoMCL's clade counts read one clade per line, as `Microsporidia: 49 / 51`, without the
tabs and spaces the site indents them with.

## 2026-10-15 - Hidden text is not read

`strip_html_tags` drops an element a site styles `display:none` together with its text.
A site writes a sort key there before the value it shows: OrthoMCL's BLAST `evalue`
reads `7.0E-161`, not the sort key and the value run together.

## 2026-10-14 - OrthoMCL's phyletic expression has a grammar here

`PhyleticExpression` parses, writes and reads aloud OrthoMCL's `phyletic_expression`, and
`check_expression` refuses, on the parameter it was stated in, a code the taxonomy lacks and
a unit every group meets or none can, counted over `PhyleticTree.species_under`. `ortho_taxonomy_of` builds a `PhyleticTree` from OrthoMCL's taxon tables through the new
`PhyleticTree.from_taxa`, so both phyletic searches share one tree, one code set and one
refusal ([site-model parameters](wdk/model/site-model-parameters.md)).

## 2026-10-12 - Open paths travel as one shared guest

The client sends no request without a token and holds no deployment token:
`veupathdb_auth_token` left the settings and `resolve_veupathdb_auth_token` left
`veupathdb.auth_context`. A request with no researcher token travels as one guest token,
minted once per process by `veupathdb.guest_token.GuestTokens` and sent on every site and
on EDA ([transport-quirks](wdk/rest/transport-quirks.md)). A site that refuses the guest
raises `WDKLoginRequiredError`. The shared WDK cookie jar never stores an `Authorization`
cookie ([WDK-AUTH-002](wdk/rules/auth-and-transport.md)). The recorders act as the
registered test account named by `WDK_TEST_TOKEN` or `WDK_TEST_EMAIL`/`WDK_TEST_PASSWORD`,
and `veupathdb.testing.hermetic_guest_tokens` mints a guest with no network for a hermetic suite.

## 2026-10-10 - A range value reads its JSON text

`param_value_from_raw` reads a `number-range` or `date-range` value given as the JSON text
of its object, the form WDK sends as a range's `initialDisplayValue` and takes on the wire.
Other text for a range kind is refused with `ValueError`.

## 2026-10-09 - A search waits in its turn's line, the host's gate and the site's slots

A request that runs a search takes the line of its turn on its site (`search_turn`), the
gate the host installs (`use_search_gate`, called with a `SearchRequest`), then one of the
site's slots; each waits first come first served and none refuses
([decision](decisions/a-search-waits-in-line-and-the-host-owns-the-gate.md)).
`HIGH_SPEED_SNP_SEARCHES` names the thirteen searches ApiCommonModel runs on the
High Speed SNP Search plugins ([WDK-HTTP-006](wdk/rules/auth-and-transport.md)). A client
learns the search of each step and the tree of each strategy it creates or reads, so a
step or strategy request names its searches. `budget_seconds` on `post` and
`run_search_report` bounds a request from its send. `Observer.on_wdk_search_wait` reports each wait.
`HTTPClient` takes a `site_id`, and the connection pool sizes are constants.

## 2026-10-09 - Tests run against QA, and a deployment names its site list

The package ships no default site list: `load_sites_config` raises
`SitesConfigNotSetError` when `VEUPATHDB_SITES_CONFIG` names no file, and the production
list is `docs/sites/production.yaml`. The wheel carries the QA list at
`veupathdb.testing.QA_SITES_FILE`; every test and every recorder reads it, and no
recorder takes an option that reaches another list. The bodies recorded on production
moved to `fixtures-production-backup-2026-10-09/`; `verify` names each missing body and
every test that reads one is skipped with `NEEDS_QA_RECORDING`.
`scripts/check-test-sites.mjs` fails on a production or beta host outside `docs/`
([decision](decisions/tests-run-against-qa-and-a-deployment-names-its-sites.md)).

## 2026-10-07 - The portal's project id is UniDB

The `veupathdb` site's `project_id` is `UniDB`, the id the portal's WDK `GET /service`,
its page config and VDI's install targets name; `EuPathDB` made EDA answer 404 "Invalid
project ID", site search find no searches, datasets, pathways or compounds, and a VDI
upload name a target VDI does not install to.
`tests/live/test_every_site_names_its_wdk_project.py` checks every site's `project_id`
against its WDK `GET /service`. `veupathdb-py` is 0.1.0b3.

## 2026-10-06 - A search is sent once, a site runs a few at a time, and every request names its sender

A request that makes WDK run a search (`runs_a_search`: a report, a step or strategy read,
an analysis run) waits for one of `veupathdb_concurrent_searches_per_site` slots (default 4)
on its site's client and is not sent again after a 5xx or a timeout, because WDK keeps
running the first search ([WDK-HTTP-005](wdk/rules/auth-and-transport.md)). A connection
that never opened and the delayed-result sentinel are still retried. Every client that
reaches a VEuPathDB service sends `veupathdb_user_agent` (default `veupathdb-py/<version>`;
a host sets its own). The WDK connection pool is 64, from 1000. `veupathdb-py` is 0.1.0b2.

## 2026-10-04 - A report sends tree leaves, and a label comparator needs a categorical shape

`VEuPathDBClient.expand_tree_params_to_leaves` reads the search and sends each parent
term of a `countOnlyLeaves` tree as its leaves through `leaves_of_tree_values`
(`wdk/tree_leaves.py`); `create_step` and `run_search_report` both send their parameters
through it, so a step and a report of one configuration send the same leaves
([WDK-VOCAB-002](wdk/rules/parameters-and-vocabularies.md)). A report with no parameters
reads no search. A transport failure names the exception class when its text is empty:
"Request failed after retries: ReadTimeout". `validate_compute_config` refuses a
comparator group of labels alone on a variable whose `dataShape` is not `categorical`,
`ordinal` or `binary`, and names the variable and its shape; a `continuous` variable is
compared by bins with `min` and `max` ([computes-and-jobs](eda/computes-and-jobs.md)).
`ValueVariableFacts` carries `data_shape` and `LabeledRangeFacts` carries `min`.
A configuration with no term list names no tree parent, so it reads no search
definition (`tree_leaves.holds_a_term_list`). `veupathdb-py` is 0.1.0a22.

## 2026-10-03 - The PCA compute and four statistical plots are read

`EdaClient` runs `dimensionalityreduction` through the existing submit and poll, reads its
computed variables with `compute_meta` (`POST /computes/{name}/meta`, which answers only
`text/plain`), and reads `scatterplot`, `two_by_two`, `contingency_table` and `boxplot`
into typed models that refuse misaligned parallel arrays. Six bodies are recorded on
`STUDY_e973eadd57` and bound in `eda_schemas`, with ten new specification defects and the
`retyped-on-the-wire` kind ([rest-surface](eda/rest-surface.md)). The deployment answers
every twobytwo request with a 400 R evaluation failure, so the 2x2 shape follows the R
producer ([visualizations](eda/visualizations.md)).

## 2026-09-30 - A failed rnaseqrc import is the plugin's fault, not a `label` column

[vdi-surface](wdk/rest/vdi-surface.md) no longer says a sample-details column named `label`
stops an rnaseqrc import. Byte-identical uploads with no such column failed with
`import: failed` and exit 255 twice and installed twice on plasmodb. The wrangler exits
255 only through `stop_unexpected_error`, which the rnaseqrc path reaches when a Claude API
call of its annotation step fails. A `failed` import takes a new upload of the same files;
an `invalid` import names what is wrong with the data.

## 2026-09-28 - A filter parameter's term summary is read

`get_ontology_term_summary` calls
`POST /record-types/{recordType}/searches/{searchName}/{paramName}/ontology-term-summary`
with `ontologyId`, `filters` (each a filter clause in its wire form) and
`contextParamValues`, and reads `WDKOntologyTermSummary`: `valueCounts` of
`WDKOntologyTermValueCount` (`value`, `count`, `filteredCount`), `internalsCount` and
`internalsFilteredCount`. [WDK-PARAM-014](wdk/rules/parameters-and-vocabularies.md)
records that the response carries no display name: a value is its own label, and a
term's label is the `display` of its node in the parameter's `ontology`. The fixture
`ontology_term_summary_ngs_snps_sex` holds plasmodb `GenesByNgsSnps.variation_sample_meta`
term `VAR_68bb04bd` (`sex`) under P. falciparum 3D7: `female` 6, `male` 6, 12 samples.
`veupathdb-py` is 0.1.0a20.

## 2026-09-27 - The organism parameter is the one WDK marks

[WDK-PARAM-013](wdk/rules/parameters-and-vocabularies.md) records that WDK publishes a
parameter's `<propertyList>`s under `properties`, and that ApiCommonModel marks an
organism parameter with `organismProperties`. `WDKBaseParameter.is_organism` reads the
mark. `extract_output_organisms` takes a map from a search name to its marked parameter
and no longer recognizes `organism` and `text_search_organism` by name, which missed
`organismSinglePick` and `organism_select_none`. An ortholog step with no target value
now answers unknown instead of its input's organism. Two fixtures are recorded,
plasmodb `GenesByNgsSnps` and vectorbase `GenesByGeneModelChars`; over every transcript
search on both sites, no search carries two marked parameters. `ms_assay` and
`ptm_assay` are marked too, and their values are experiments under organism branches.

## 2026-09-26 - A filter clause's value takes the shape its facet parses

[WDK-PARAM-012](wdk/rules/parameters-and-vocabularies.md) records that
`FilterParamNewStableValue` reads a `date` clause and a `number` clause with
`isRange: true` as an object of `min` and `max`, and a `string` clause and a `number`
clause with `isRange: false` as a list. On plasmodb.org a member list on the range facet
`variants_per_kb` of `GenesByVariantCharacteristics` is refused with
`JSONObject["value"] is not a JSONObject`. The rule is anchored in `veupathdb-mcp`, where
a clause is bound to its facet; this client needed no change, because a clause's
`value` was then any JSON value.

## 2026-09-24 - A search report takes view filters, and a gene-id distribution is recorded

`run_search_report` takes `view_filters`, sent as `viewFilters` at the top level of the
search report body beside `searchConfig` and `reportConfig` (WDK-FILTER-003), the way
`get_step_answer` does. With none given the body carries no `viewFilters` key. Live on
plasmodb, `GenesByMolecularWeight` on P. falciparum 3D7 between 50000 and 52000 Da
returned 85 transcript rows for 84 genes, and 84 rows under
`representativeTranscriptOnly`.

`eda_capture` records `/distribution` reads beside the analysis documents:
`DISTRIBUTION_CAPTURES` declares each request, and `record` writes the body with the
first 20 histogram bins and whole statistics, and a provenance entry that states the
cut. The four `gene_id_distribution_*` fixtures hold the `VEUPATHDB_GENE_ID`
distribution of the RNA-Seq and the phenotype study, under one example subset and
under none, bound to `VariableDistributionPostResponse` in `eda_schemas`.
`veupathdb.testing.eda_fixtures.recorded_distribution` reads one as an
`EdaDistributionResponse`. `EdaClient.distribution` builds its body through the new
`distribution_body`, which the capture sends too.

## 2026-09-24 - A user dataset and an EDA analysis never travel as the deployment

Every `VdiClient` call, and every `EdaClient` path under `/users/`, takes its token from
`veupathdb_auth_token_ctx` or the client's own `auth_token=` through the new
`resolve_user_auth_token` in `veupathdb.auth_context`, and raises `WDKLoginRequiredError`
before a request is built when neither carries one. Before this, both fell back to
`VEUPATHDB_AUTH_TOKEN`, so a VDI publish, poll or delete made with no request token ran as
the deployment's service account. EDA study, subsetting and compute paths keep the
settings fallback. The rule is [WDK-AUTH-005](wdk/rules/auth-and-transport.md); the name
is not on the published surface. `veupathdb-py` is 0.1.0a16.

## 2026-09-23 - An analysis document holds every compute the site offers

`EdaComputation.descriptor` is a left-to-right union: `EdaDifferentialExpressionDescriptor`
(the old `EdaComputationDescriptor`, renamed), `EdaPassDescriptor` for the pass-through
compute every plain visualization hangs off, and `EdaOtherComputeDescriptor` for every
other plugin and for a DE compute the EDA app has not finished configuring. The alias is
`EdaComputeDescriptor`. `EdaVisualization.descriptor` is `EdaVolcanoDescriptor` or
`EdaOtherVisualizationDescriptor`, and both keep `thumbnail` and `applicationContext`; the
volcano configuration keeps the plot settings the app stores. A computation's and a
visualization's `display_name` is `None` when the site stores none.
`differential_expression_computations` returns the complete DE computations of a
descriptor in order, each an `EdaDifferentialExpressionComputation` that holds the
`computation` as stored beside its narrowed `descriptor`. Every node of the stored
document keeps the keys it does not model (`extra="allow"` on `EdaStoredModel`; the
other EDA models still drop them, as they are responses or request bodies). A node
read from the site dumps with `exclude_unset=True` exactly as stored; a node built here
dumps with its defaults. `analysis_descriptor_patch` writes a PATCH body that way,
deciding per computation and per visualization by whether the descriptor's `type` is
in `model_fields_set`, and `patch_descriptor` sends it. The anchor is the recorded
`analysis_detail_pass_and_de` fixture, which `python -m veupathdb.devtools.eda_capture
record` writes (create, PATCH, GET, DELETE); `Computation.displayName` joins the RAML
spec defects. See [rest-surface](eda/rest-surface.md). `EdaAnalysesClient.collection_path`
is public. `veupathdb-py` is 0.1.0a15.

## 2026-09-23 - The identity read answers fast or raises

`fetch_current_user` makes one attempt under a 10 s deadline, where every other read keeps
three attempts under the site's timeout. `HTTPClient.get` takes an `attempts` keyword,
three by default. The read returns `None` only when the request carries no token or the
site answers 401 or 403; a site that does not answer raises `WDKError` (502 past the
deadline, on a transport timeout or a refused connection, the site's own status for a
5xx), so a consumer can tell an outage from a signed-out user. An unknown site raises
`SiteNotFoundError` and an unreadable profile raises, where both were `None` before.
See [transport-quirks](wdk/rest/transport-quirks.md).
`veupathdb-py` is 0.1.0a14.

## 2026-09-23 - A search-config update starts from the step's own config

`update_step_search_config` keeps the step's own filters, column filters and weight,
and replaces its `parameters` map whole with the caller's map, every input-step value set
to the value the step holds. The caller's weight replaces the step's only when the caller
sets one. The body always carries `parameters`, empty for a search without any (WDK
resets every key the body omits). On the update path a failed catalog read of the
input-step names raises, and a step that holds no value for an input refuses the write
before it reaches WDK (WDK-STEP-003). Step creation still proceeds on a failed catalog
read, because the create endpoint takes no record type. `update_step_filters` builds its
body the same way.

`get_step_records` and `get_step_answer` take `view_filters`, sent as `viewFilters` at the
top level of the step report body beside `reportConfig` (WDK-FILTER-003). A transcript
step reports one row per transcript while its count is of genes, so a caller that pages
genes sends `representativeTranscriptOnly`. With no view filters the body is unchanged.
The two methods no longer take `user_id`: no consumer passed one, and they read as the
session's user.
`veupathdb-py` is 0.1.0a13.

## 2026-09-22 - One step read serves a search-config update

`update_step_search_config` reads the step once and takes both its filters and its
input-step values from that read. `veupathdb-py` is 0.1.0a12.

## 2026-09-22 - A search-config update carries the step's own inputs

`update_step_search_config` reads the step back and sends every input-step
(AnswerParam) value at the value the step holds, whatever the caller states for it
(WDK-STEP-003: the endpoint refuses a changed input, and the client sent none).
Before this, a change to a transform's own parameter could not be pushed.
`veupathdb-py` is 0.1.0a11.

## 2026-09-11 - The signing-key reset is published

`forget_signing_keys` is on `veupathdb.wdk`. A consumer's test suite that fakes a WDK
login drops the OAuth signing-key cache through the surface, so no consumer reads the
module that holds it. `veupathdb-py` is 0.1.0a10.

## 2026-09-11 - One token resolution, a declared surface, and every rule proven here

WDK, EDA and VDI resolve the request's token through one function,
`veupathdb.auth_context.resolve_veupathdb_auth_token`: the contextvar, then the client's
own `auth_token`, then settings. `EdaClient` and `VdiClient` take an `auth_token`
keyword, so a deployment that exports one environment variable reads an EDA study as it
reads a WDK search list. One WDK rule still stands above the order: a path under
`/users/` is refused unless the contextvar carries the token.

Sixteen surfaces are published, each declaring `__all__`, all of them checked in at
`tests/unit/published_surface.json`. `tests/unit/consumer_imports.json` records the
names the two in-house consumers read under the surface each one reads them from, and
the gate fails when a name stops being published on that surface.
`veupathdb.wdk._failures` stays private and `veupathdb.wdk` publishes the three names
its readers need.

The two schema readers are a `devtools` extra. The wheel already shipped
`veupathdb.devtools`, and now an installed copy can import it.

Installing a settings source drops the router, the cached sites config and every
per-site client cache built from the previous one. `reset_site_router` publishes the
same reset, and this package's own conftest uses it instead of reaching into a private
signing-key cache.

The login refusal states the condition rather than a feature list, and names no entity
this package does not model. Three docstrings state what their symbol is rather than
which layer called it, and `tests/unit/test_package_boundary.py` fails on a caller's
vocabulary in a docstring.

Every rule status names a test this repository runs. The 36 that named another
repository are now 29 hermetic cases under `tests/unit/rules/`, two live cases, and
five `PARTIAL` - four hermetic and one live - where the named case holds the half that
can be held. The run reports
78 rules: 73 enforced, 5 partial, 0 unenforced.

The WDK and EDA trees state WDK and EDA, with the client as the actor. The application's
mapping, its authority ranking and its two verification sites left for
`pathfinder: docs/knowledge/wdk/strategist/`; `tests/unit/test_bundle_subject.py` fails on
the application's name anywhere under `wdk/` or `eda/`. One paragraph was deleted rather
than moved: it described `StepValidation` defaults the tree has not had since the field
became `StepValidation | None`.

- The two visible phyletic species lists are `PHYLETIC_LIST_PARAMS` on
  `veupathdb.domain.parameters`. The five names of a phyletic search are the two
  structural maps, these two lists and the derived pattern, and the suite asserts that
  partition. At its next tag `veupathdb-mcp` deletes its own `PHYLETIC_LIST_PARAMS` from
  `catalog/param_formatting.py`, drops it from its published surface and reads this one
  at its three call sites; `pathfinder` moves one import line.

- `build_wdk_step_tree` and `MissingWDKStepIdError` join `walk_wdk_step_tree` in
  `veupathdb.wdk.step_tree`, and `resolve_record_type` is `veupathdb.wdk.record_types`.
  Both are `veupathdb.wdk` and not `veupathdb.domain.strategy`, because each one names a
  WDK wire model and no module of the domain package names a module of `veupathdb.wdk`.
  `veupathdb.wdk` now names four modules of the strategy package, and all four state WDK
  shapes. At its next tag `veupathdb-mcp` deletes `wdk/step_tree.py` and
  `wdk/record_types.py`, imports the three names from here and drops them from its
  surface; `pathfinder` moves one import line in `services/strategies/sync.py`.

- Nine shapes a consumer constructs are published: `InputStepValue`, `PhyleticNode`,
  `WDKVocabNodeData` and `collect_leaf_terms` on `veupathdb.domain.parameters`, and
  `AiExpressionReport`, `SiteSearchResponse`, `SiteSearchStreamRecord`, `WDKFilterParam`
  and `WDKReporter` on `veupathdb.wdk`. Eight of them are the inner shape of a name that
  was already published, and none of them is a test double.
  `tests/unit/consumer_imports.json` measures the tool server's suite beside its `src`,
  so a rename of a shape that suite builds fails here. At its next tag `veupathdb-mcp`
  rewrites fifteen imports onto the package surface.

## 2026-09-10 - The authoring model leaves, and an unbound parameter is a parameter

`session`, `operations/`, `spec_diff`, `combination_check`, `build_outcome`,
`operational_spec`, `constraints`, `SyncStateProtocol` and `PersistedStrategyGraph`
left `domain/strategy/` for the consuming application. What is left states WDK's own
shapes: the step tree, the keyed step map, the traversal over both, the combine
operators, the validation bundle and the organism scope rule.

`StepStatus` and `step_status` left with them. Four states saying whether a step has
reached WDK yet are a build lifecycle over the keyed map, and WDK states no such
enum. `StrategyStep` and `is_computable` stay, so the lifecycle reads them across the
seam and `veupathdb-mcp`, which names neither status symbol, is untouched.

WDK-VALID-004 anchored that lifecycle. It now anchors `StepValidation.rejects` and
the tests beside it: the half of the rule a client owns is the claim it reads back,
and that claim is the validation bundle.

`OpenSlot` split on the line its readers already draw. The parameter name, the
question and the vocabulary are `UnboundParameter` in
`veupathdb.domain.parameters.unbound`, which is what the MCP server's parameter
binding builds and reads. The criterion a slot is attached to is the spec's, so it
left with the spec. There is no forwarding module at the old path: `veupathdb-mcp`
names the new one at its next release.

The `WireParams` alias moved into `veupathdb.wdk.value_decoding`, so `veupathdb.wdk`
names two modules of this package and both are WDK shapes.

WDK-STRAT-006 anchors the step node's `secondary_input` and the tree tests beside it.
The rule is about the shape a client can express, and the shape is what stayed.

The consuming application's card said the cut costs 47 edges out of `veupathdb.wdk`.
That count was measured before the split. Measured here the edge set was four lines
into three modules, all of them WDK shapes.

## 2026-09-09 - The refusal base takes the host's code enum, the strategy prefix leaves, and an absent experiment count reads None

`VEuPathDBError` is generic in its code enum, so a host application puts its own
error hierarchy under this base instead of maintaining a parallel one. The client's
own refusals name `VEuPathDBErrorCode`; a handler that takes any refusal names the
bound.

The reserved prefix that marks a helper strategy is now a settings field with a
neutral default. It named one product and was written into the user's real VEuPathDB
account. A deployment that already wrote helper strategies states its historical
prefix in the same change that takes this release, or those strategies stay in the
account unmatched.

`env_ignore_empty=True` is stated in the settings docstring and asserted in the
suite, because a blank environment variable resolving to the field default is the
behaviour that keeps a validator unnecessary.

An `aiExpression` entry that answers `present` carries the summary and
`basedOnIncompleteData` and no experiment counts; the site writes `numExperiments`,
`numExperimentsComplete` and the `experimentStatus` map only on the branches that answer
no summary. The two counts are `int | None` now, so a reader tells an absent count from a
count of zero. A consumer that compares them handles `None` as "the site stated nothing".
`basedOnIncompleteData` is modelled beside them as `bool | None`, so a consumer can caveat
a summary the site generated over part of the experiment set. WDK-ANS-009 states the
measured `present` shape. The recorded aiExpression bodies now hold a `present` entry and
an `experiments_incomplete` one, and their fixture names say which is which.

Each experiment line of that summary also names its experiment and its assay, so
`AiExperimentSummary` reads `experiment_name` and `assay_type` beside the six keys it
already read. Those keys are snake_case on the wire, so the model states them as they
arrive. A tool that quotes a summary line can now say which experiment it came from
instead of quoting a dataset id.

## 2026-09-08 - The small client moves arrive, and the app prose leaves

`GET /users/current` and its typed profile, the two EDA validation predicates, the
OpenTelemetry observer adapter, the WDK capture transport and the orphaned-step delete
moved in from the consuming application. `veupathdb_oauth_url` moved in from the MCP
server's settings, because the function that reads it is this client's.

Four sections that spoke about the consuming application left: the three EDA
"what this means" sections and the step-analysis usage note. What names a module in
another repository is now written as a citation - `pathfinder:` or `veupathdb-mcp:` -
and every path that still spelled the pre-split `integrations/veupathdb/` tree names
this package instead. WDK-AUTH-004 is enforced here now that `password_logout` has a
test in this suite.

## 2026-09-08 - ruff format owns the bundle's Python blocks

`ruff format` formats Python code blocks inside markdown from ruff 0.16, so
`uv run ruff format --check .` now covers every file in this bundle as well as
`src` and `tests`. A Python block here is formatted code, not free text.

## 2026-09-05 - The bundle arrives with the client

The WDK model, REST and rule bundles and the whole EDA bundle moved here from
PathFinder's `docs/knowledge/`, with every anchor and every named test repointed at
this tree. A rule whose enforcement lives in the consuming application is `UNENFORCED`
here, with a `reason` naming the consumer's test: 37 of the 78 rules are in that state,
and the count is the honest measure of what this repository's own suite holds.

PathFinder keeps the eight `WDK-MAP` rules, because a mapping rule is an invariant of
the application rather than a fact about WDK.
