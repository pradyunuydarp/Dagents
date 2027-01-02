(** JSON codec for Dagents shared IR.

    This module is the boundary between service/CLI JSON payloads and the typed
    OCaml intermediate representation. Parser functions raise
    [Invalid_argument] with a field-specific message when required JSON does
    not match the expected shape. Serializer functions produce stable API field
    names used by tests and demo scripts. *)

open Dagents_common_ir

(** Parse a JSON workload spec into typed manifest-compiler input.

    Raises [Invalid_argument] for a Compose spec with a string, or an object
    key, that is not valid UTF-8, such as an escaped lone surrogate.

    Example test case:
    {[
      let spec = workload_spec_of_yojson (`Assoc [ ("components", `List []) ]) in
      assert (spec.namespace = "dagents")
    ]} *)
val workload_spec_of_yojson : Yojson.Safe.t -> workload_spec
(** Serialize one rendered workload manifest to JSON. *)
val yojson_of_workload_manifest : workload_manifest -> Yojson.Safe.t
(** Serialize a full workload plan, including combined YAML, to JSON. *)
val yojson_of_workload_plan : workload_plan -> Yojson.Safe.t

(** Parse a JSON source spec into typed dataset-compiler input. *)
val source_spec_of_yojson : Yojson.Safe.t -> source_spec
(** Serialize source validation output for API/CLI callers. *)
val yojson_of_source_validation_result : source_validation_result -> Yojson.Safe.t
(** Serialize derived source metadata. *)
val yojson_of_source_metadata : source_metadata -> Yojson.Safe.t
(** Serialize a compiled extraction plan. *)
val yojson_of_extraction_plan : extraction_plan -> Yojson.Safe.t
(** Parse a JSON schema contract for validation. *)
val schema_contract_of_yojson : Yojson.Safe.t -> schema_contract
(** Parse a JSON quality rule.

    Example test case:
    {[
      let rule =
        quality_rule_of_yojson
          (`Assoc
             [
               ("ruleId", `String "id-required");
               ("field", `String "id");
               ("operator", `String "non_null");
             ])
      in
      assert (rule.operator = NonNull)
    ]} *)
val quality_rule_of_yojson : Yojson.Safe.t -> quality_rule
(** Parse a JSON list of transform operations. *)
val transform_operations_of_yojson : Yojson.Safe.t -> transform_operation list
(** Serialize a schema validation report. *)
val yojson_of_schema_validation_report : schema_validation_report -> Yojson.Safe.t
(** Serialize one quality result. *)
val yojson_of_quality_result : quality_result -> Yojson.Safe.t
(** Serialize an aggregate quality report. *)
val yojson_of_quality_report : quality_report -> Yojson.Safe.t
(** Serialize a transform plan and its output schema. *)
val yojson_of_transform_plan : transform_plan -> Yojson.Safe.t
(** Serialize records to JSON arrays of objects. *)
val yojson_of_records : record list -> Yojson.Safe.t
(** Parse JSON arrays of objects into typed records. *)
val records_of_yojson : Yojson.Safe.t -> record list

(** Parse a JSON pipeline definition. *)
val pipeline_definition_of_yojson : Yojson.Safe.t -> pipeline_definition
(** Serialize a compiled pipeline with execution targets. *)
val yojson_of_pipeline : compiled_pipeline -> Yojson.Safe.t

(** Serialize a dataset profile. *)
val dataset_profile_to_yojson : dataset_profile -> Yojson.Safe.t
(** Serialize a model-route plan. *)
val route_plan_to_yojson : route_plan -> Yojson.Safe.t

(** Parse a restriction request for the Ethical-Restriction Rails.

    Defaults are deliberately conservative: an unclassified field is treated as
    [HighSensitivity] and an attribute without an explicit [verified] flag is
    treated as unverified, so a careless payload cannot widen what the planner
    permits.

    Example test case:
    {[
      let request =
        restriction_request_of_yojson
          (`Assoc
             [
               ("requestId", `String "r-1");
               ("boundary", `String "before_send");
               ("requester", `Assoc [ ("requesterId", `String "svc") ]);
               ("classification", `Assoc [ ("classificationId", `String "c-1") ]);
               ("requestedFields", `List [ `String "age" ]);
               ("granularity", `String "row");
             ])
      in
      assert (request.classification.default_sensitivity = HighSensitivity)
    ]} *)
val restriction_request_of_yojson : Yojson.Safe.t -> restriction_request
(** Serialize a compiled restriction plan, including its filtering score. *)
val yojson_of_restriction_plan : restriction_plan -> Yojson.Safe.t
(** Parse one Know-Your-User attribute. *)
val kyu_attribute_of_yojson : Yojson.Safe.t -> kyu_attribute
(** Serialize one Know-Your-User attribute. *)
val yojson_of_kyu_attribute : kyu_attribute -> Yojson.Safe.t
(** Parse the party making a governance request. *)
val requester_of_yojson : Yojson.Safe.t -> requester
(** Serialize a computed trust assessment. *)
val yojson_of_kyu_assessment : kyu_assessment -> Yojson.Safe.t
(** Parse a data classification from the policy knowledge base. *)
val data_classification_of_yojson : Yojson.Safe.t -> data_classification
(** Parse a question about the use of a classification. [use] is ["request"]
    (with [classification] and the nullable [registered]) or ["register"]
    (with [classification] and the nullable [contributed]). *)
val policy_use_of_yojson : Yojson.Safe.t -> policy_use
(** Serialize a policy answer: [allowed], [refusal] (or [null]) and [reason]. *)
val yojson_of_policy_answer : policy_answer -> Yojson.Safe.t

(** Parse a federated round manifest. *)
val round_manifest_of_yojson : Yojson.Safe.t -> round_manifest
(** Serialize a round manifest back to its wire shape. *)
val yojson_of_round_manifest : round_manifest -> Yojson.Safe.t
(** Parse one site's standing enrolment in a study. *)
val site_registration_of_yojson : Yojson.Safe.t -> site_registration
(** Serialize one site registration. *)
val yojson_of_site_registration : site_registration -> Yojson.Safe.t
(** Serialize a compiled round plan, including exclusions and their reasons. *)
val yojson_of_round_plan : round_plan -> Yojson.Safe.t
(** Parse one site's returned round result. *)
val site_result_of_yojson : Yojson.Safe.t -> site_result
(** Serialize one site result. *)
val yojson_of_site_result : site_result -> Yojson.Safe.t
(** Parse the optional [selectedSites] value of a readiness input.

    [None] (the key is absent) and [null] give [Unchecked]; a list of strings
    gives [Selected]. Anything else raises [Invalid_argument].

    Example test case:
    {[
      assert (selection_of_yojson None = Unchecked);
      assert (selection_of_yojson (Some (`List [ `String "a" ])) = Selected [ "a" ])
    ]} *)
val selection_of_yojson : Yojson.Safe.t option -> selection
(** Serialize an aggregation-readiness verdict. *)
val yojson_of_aggregation_readiness : aggregation_readiness -> Yojson.Safe.t
(** Parse one release gate and its comparison. *)
val release_gate_of_yojson : Yojson.Safe.t -> release_gate
(** Serialize a release decision and its per-gate evidence. *)
val yojson_of_release_decision : release_decision -> Yojson.Safe.t
(** Parse an aggregation method, bare name or parameterized object. *)
val aggregation_method_of_yojson : Yojson.Safe.t -> aggregation_method
(** Serialize an aggregation method as a parameterized object. *)
val yojson_of_aggregation_method : aggregation_method -> Yojson.Safe.t
(** Parse the release decision stored with a candidate.

    An unstated [guardPermitted] is [false] and an unstated [metricsSource] is
    [MetricsSourceUnrecorded], so a decision that does not say both cannot lead
    to a release. *)
val recorded_release_decision_of_yojson : Yojson.Safe.t -> recorded_release_decision
(** Parse one model lifecycle event: [registered], [aggregated],
    [release_evaluated] or [approval_requested], named by its ["kind"].

    A [release_evaluated] event may carry [storedDecision], the decision the
    version already holds, with the keys [roundId], [action],
    [guardPermitted], [baselineVersion], [metricsSource] and [gateResults]
    (each gate result with [gateId], [outcome], [observed], [threshold] and
    [detail]). Every key is required; [baselineVersion], [metricsSource],
    [observed] and [threshold] may be [null], and a [null] [metricsSource] is
    [MetricsSourceUnrecorded]. The event then also requires its own
    [guardPermitted], [roundId], [baselineVersion], [metricsSource] and
    [gateResults], and reads as [ReleaseEvaluatedWithStoredDecision].

    Without [storedDecision], or with [null], the event reads as
    [ReleaseEvaluated], exactly as before the key existed. Its [roundId],
    [baselineVersion], [metricsSource] and [gateResults] are then optional,
    but come all together or not at all, and are checked when given.

    Example test case:
    {[
      let event =
        lifecycle_event_of_yojson
          (`Assoc
             [
               ("kind", `String "release_evaluated");
               ("status", `String "candidate");
               ("action", `String "release");
               ("storedDecision", `Null);
             ])
      in
      assert (event = ReleaseEvaluated { status = ModelCandidate; action = ReleaseCandidate; guard_permitted = false })
    ]} *)
val lifecycle_event_of_yojson : Yojson.Safe.t -> lifecycle_event
(** Parse a model lifecycle request, [{"version": ..., "event": {...}}].

    Example test case:
    {[
      let request =
        lifecycle_request_of_yojson
          (`Assoc
             [
               ("version", `String "model-2");
               ("event", `Assoc [ ("kind", `String "registered") ]);
             ])
      in
      assert (request.lifecycle_event = Registered { requested_status = RequestCandidate; released_version = None })
    ]} *)
val lifecycle_request_of_yojson : Yojson.Safe.t -> lifecycle_request
(** Serialize one status change, with a [null] [fromStatus] for a new version. *)
val yojson_of_status_change : status_change -> Yojson.Safe.t
(** Serialize a lifecycle outcome: [allowed], [refusal], [reason], [statusChanges]. *)
val yojson_of_lifecycle_outcome : lifecycle_outcome -> Yojson.Safe.t

(** Parse what recovery knows about one stored round:
    [{"status", "phase", "readable", "updatesKept", "candidateRegistered",
    "oldestUpdateAgeSeconds", "updateMaxAgeSeconds"}].

    Every key is required. [oldestUpdateAgeSeconds] is [null] or a finite
    number of 0 or more; [updateMaxAgeSeconds] is [null] or a finite number
    above 0. An unknown status or phase, a value of the wrong type or a
    missing key raises [Invalid_argument].

    Example test case:
    {[
      let request =
        round_recovery_request_of_yojson
          (`Assoc
             [
               ("status", `String "dispatched");
               ("phase", `String "training");
               ("readable", `Bool true);
               ("updatesKept", `Bool false);
               ("candidateRegistered", `Bool false);
               ("oldestUpdateAgeSeconds", `Null);
               ("updateMaxAgeSeconds", `Int 86400);
             ])
      in
      assert (request.recovery_status = RoundDispatched)
    ]} *)
val round_recovery_request_of_yojson : Yojson.Safe.t -> round_recovery_request
(** Serialize a recovery verdict: [verdict] (["keep"] or ["close"]), [reason]
    ([null] for a kept round) and [message]. *)
val yojson_of_round_recovery : round_recovery -> Yojson.Safe.t
(** Parse one job and what the site knows about it:
    [{"step", "job", "model", "site"}]. [model.state] is required:
    ["not_checked"], ["missing"], ["malformed"] or ["given"]. *)
val job_request_of_yojson : Yojson.Safe.t -> job_request
(** Serialize a job answer: [allowed], [refusal], [reason], [digestVerified]
    and [permittedFields]. *)
val yojson_of_job_answer : job_answer -> Yojson.Safe.t
(** Parse a question about one step on a round: [{"roundId", "round", "step"}].
    [round] is [null] when the id is not stored. *)
val round_step_request_of_yojson : Yojson.Safe.t -> string * stored_round option * round_step
(** Serialize a step answer: [allowed], [refusal] and [reason]. *)
val yojson_of_step_answer : step_answer -> Yojson.Safe.t

(** Parse a deployment target: absent or [null] (Kubernetes), ["kubernetes"],
    ["compose"], or an object with a [kind]. Raises [Invalid_argument] on an
    unknown kind or placement.

    Example test case:
    {[
      assert (deployment_target_of_yojson (`String "compose") = Compose default_compose_target)
    ]} *)
val deployment_target_of_yojson : Yojson.Safe.t -> deployment_target
(** Serialize a deployment target in its object form, with every key. *)
val yojson_of_deployment_target : deployment_target -> Yojson.Safe.t
(** Serialize a Compose plan: plan id, service names, issues and the file. *)
val yojson_of_compose_plan : compose_plan -> Yojson.Safe.t
