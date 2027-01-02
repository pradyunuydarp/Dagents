(** Shared intermediate representation implementation.

    This module intentionally contains only pure type definitions, default
    values, and conversion helpers. It is the stable contract between Dagents
    functional kernels: dataset compilation, pipeline compilation, model
    routing, manifest generation, JSON encoding, and the command-line wrapper.

    The executable code here is deliberately small. Most logic lives in
    compiler-specific modules, while this file keeps the data model explicit
    and easy to pattern-match in tests. *)

(** Core enum types shared across all planner categories.

    This module is intentionally first because later modules refer to task,
    scope, source, pipeline, model, and workload variants. It lets maintainers
    find closed choice sets in one place while the [include] below preserves the
    original top-level API. *)
module Core_types = struct
  (** High-level dataset extraction mode used by profiles and routing inputs. *)
  type extraction_strategy = Tabular | TimeSeries | Text | Hybrid

  (** Dataset scope: one source boundary or an assimilated multi-source boundary. *)
  type scope_kind = Source | Assimilated

  (** ML task requested from model-routing logic. *)
  type task_type = AnomalyDetection | Classification | Forecasting | Embedding | Regression

  (** Pipeline step kind supplied by user-authored workflow definitions. *)
  type step_kind = EnrichContext | FilterItems | SummarizeItems | ProjectFields | ProfileDataset | RunModelJob

  (** Closed set of model families that the router can recommend.

      This is a sum type rather than strings so unsupported model families fail
      early during parsing instead of propagating through planning. *)
  type model_family =
    | Autoencoder
    | VariationalAutoencoder
    | Gru
    | Lstm
    | NaiveBayes
    | Transformer
    | RandomForest
    | Xgboost
    | Linear
    | Custom

  (** Runtime packaging selected for a model workload. *)
  type packaging_mode = InlineServiceCall | KubernetesJobExecution | LongRunningDeployment

  (** Connector family for dataset source specifications. *)
  type source_kind = Inline | Postgres | Mongodb | ObjectStorage

  (** Shared job state used by model and pipeline run envelopes. *)
  type job_status = Queued | Running | Completed | Failed | Cancelled

  (** Kubernetes resource kind emitted by the manifest compiler. *)
  type workload_kind = Deployment | Job | CronJob | Service | ConfigMap | ServiceAccount

  (** Execution target assigned by the pipeline compiler. *)
  type pipeline_execution_target = LocalProcess | PythonService | KubernetesJobTarget
end

include Core_types

(** Record and schema primitives.

    This module holds the smallest data shapes used by source planning,
    profiling, quality checks, and transform execution. Keeping scalar and
    record concepts separate from connectors makes the IR easier to share with
    modules that never need to know about Postgres, MongoDB, or Kubernetes. *)
module Record_types = struct
  (** Minimal scalar value algebra used for schema inference and quality checks. *)
  type value =
    | VString of string
    | VInt of int
    | VFloat of float
    | VBool of bool
    | VNull

  (** Logical input row represented as an association list. *)
  type record = (string * value) list

  (** Field name and dtype pair. *)
  type record_schema_field = {
    field_name : string;
    dtype : string;
  }

  (** Metadata about a returned record batch. *)
  type record_batch_stats = {
    record_count : int;
    truncated : bool;
  }

  (** Extracted records with inferred schema and checkpoint metadata. *)
  type record_batch = {
    records : record list;
    schema : record_schema_field list;
    next_checkpoint : Yojson.Safe.t option;
    stats : record_batch_stats;
  }
end

include Record_types

(** Source and extraction contracts.

    Source-specific records live together so connector ownership is clear.
    Dataset, LMA, GMA, and pipeline code can depend on this group without
    pulling in workload or pipeline execution types. *)
module Source_types = struct
  (** Field-level sort instruction. *)
  type selection_sort = { field : string; direction : string }

  (** External connection identifier plus connector-specific string options. *)
  type connection_ref = {
    connection_id : string;
    connection_options : (string * string) list;
  }

  (** Postgres-specific declarative read selection. *)
  type postgres_selection = {
    sql : string option;
    table : string option;
    columns : string list;
    where_clause : string option;
    order_by : string list;
  }

  (** MongoDB-specific declarative read selection. *)
  type mongo_selection = {
    database : string;
    collection : string;
    filter_json : Yojson.Safe.t option;
    projection_json : Yojson.Safe.t option;
    sort : selection_sort list;
  }

  (** Object-storage-specific declarative file selection. *)
  type object_storage_selection = {
    uri : string option;
    prefix : string option;
    glob : string option;
    compression : string option;
  }

  (** Connector-specific source selection payload. *)
  type source_selection =
    | InlineSelection of record list
    | PostgresSelection of postgres_selection
    | MongoSelection of mongo_selection
    | ObjectStorageSelection of object_storage_selection

  (** Source extraction batching limits. *)
  type source_batching = {
    batch_size : int;
    max_records : int option;
  }

  (** Complete source contract consumed by the dataset compiler. *)
  type source_spec = {
    source_id : string;
    source_kind : source_kind;
    connection_ref : connection_ref option;
    selection : source_selection;
    format : string;
    schema_hint : (string * string) list;
    batching : source_batching;
    checkpoint : Yojson.Safe.t option;
    options : (string * string) list;
  }

  (** API wrapper for inline data, a full source, or a registered source id. *)
  type dataset_input = {
    inline_records : record list;
    source : source_spec option;
    source_id_ref : string option;
  }

  (** Blocking errors and non-blocking warnings from source validation. *)
  type source_validation_result = {
    valid : bool;
    errors : string list;
    warnings : string list;
  }

  (** Metadata that can be derived from a source specification. *)
  type source_metadata = {
    source_id : string;
    source_kind : source_kind;
    schema : record_schema_field list;
    estimated_records : int option;
  }

  (** Extraction partitioning selected by source options and batching. *)
  type partition_strategy =
    | SinglePartition
    | FixedSize of int
    | HashPartition of string * int
    | TimeWindow of string * string

  (** Connector-neutral extraction plan lowered from [source_spec]. *)
  type extraction_plan = {
    extraction_source_id : string;
    extraction_source_kind : source_kind;
    extraction_format : string;
    selected_fields : string list;
    predicates : string list;
    ordering : string list;
    partition_strategy : partition_strategy;
    extraction_batch_size : int;
    extraction_max_records : int option;
    extraction_checkpoint : Yojson.Safe.t option;
  }
end

include Source_types

(** Schema contract validation records.

    These types are kept apart from quality rules because schema validation is
    about field presence/type contracts, while quality rules are record-level
    predicates with severity. *)
module Schema_types = struct
  (** Declarative schema policy for required, optional, and extra fields. *)
  type schema_contract = {
    required_fields : record_schema_field list;
    optional_fields : record_schema_field list;
    allow_extra_fields : bool;
  }

  (** One field-level schema mismatch. *)
  type schema_validation_issue = {
    issue_field : string;
    expected_dtype : string;
    actual_dtype : string option;
  }

  (** Full schema validation report. *)
  type schema_validation_report = {
    schema_valid : bool;
    missing_fields : record_schema_field list;
    type_mismatches : schema_validation_issue list;
    extra_fields : record_schema_field list;
    schema_warnings : string list;
  }
end

include Schema_types

(** Data-quality rule and result types.

    Quality checks can be warning-only or blocking, which is why severity lives
    directly on rules and results. *)
module Quality_types = struct
  (** Supported data-quality operators.

      Constructors with arguments carry the threshold, pattern, or allowed value
      set needed for evaluation. *)
  type quality_operator =
    | NonNull
    | Unique
    | MinValue of float
    | MaxValue of float
    | RegexMatch of string
    | AllowedValues of string list

  (** Severity for a quality rule result. *)
  type quality_severity = Info | Warning | Error

  (** One declarative quality rule over a field. *)
  type quality_rule = {
    rule_id : string;
    field : string;
    operator : quality_operator;
    severity : quality_severity;
  }

  (** Result produced by evaluating one quality rule. *)
  type quality_result = {
    quality_rule_id : string;
    quality_severity : quality_severity;
    passed : bool;
    violations : int;
    quality_message : string;
  }

  (** Aggregate report over several quality rule results. *)
  type quality_report = {
    quality_results : quality_result list;
    blocking : bool;
    warning_count : int;
    error_count : int;
    total_violations : int;
  }
end

include Quality_types

(** Transform planning types.

    Transforms are pure record operations that can be inspected before they are
    applied to concrete records. *)
module Transform_types = struct
  (** Pure record transformation operation used by compiled transform plans. *)
  type transform_operation =
    | SelectFields of string list
    | DropFields of string list
    | RenameFields of (string * string) list
    | FilterNonNull of string list
    | CastFields of (string * string) list

  (** Transform operations plus the predicted output schema. *)
  type transform_plan = {
    transform_plan_id : string;
    operations : transform_operation list;
    output_schema : record_schema_field list;
  }
end

include Transform_types

(** Dataset profile and model-routing input types. *)
module Profile_types = struct
  (** Dataset summary consumed by model routing and planning. *)
  type dataset_profile = {
    scope_id : string;
    scope_kind : scope_kind;
    extraction_strategy : extraction_strategy;
    record_count : int;
    feature_fields : string list;
    label_field : string option;
    numeric_fields : string list;
    categorical_fields : string list;
    partition_count : int;
    suggested_models : model_family list;
  }
end

include Profile_types

(** Generic execution and API envelope types.

    These are shared response shapes rather than planner inputs. Keeping them
    grouped makes it easier to evolve service envelopes without touching source
    or workload contracts. *)
module Execution_types = struct
  (** Common run lifecycle metadata. *)
  type job_handle = {
    job_id : string;
    status : job_status;
    submitted_at : int;
    started_at : int option;
    completed_at : int option;
  }

  (** Model job envelope returned by service-facing APIs. *)
  type model_job = {
    job : job_handle;
    job_type : string;
    result : Yojson.Safe.t option;
    error : string option;
  }

  (** Pipeline run envelope returned by service-facing APIs. *)
  type pipeline_run = {
    job : job_handle;
    pipeline_id : string;
    result : Yojson.Safe.t option;
    error : string option;
  }

  (** API error shape shared across service boundaries. *)
  type error_envelope = {
    code : string;
    message : string;
    details : Yojson.Safe.t option;
    request_id : string option;
  }

  (** Generic paginated response. *)
  type 'a page_response = {
    items : 'a list;
    next_cursor : string option;
    total : int option;
  }
end

include Execution_types

(** Pipeline planning types. *)
module Pipeline_types = struct
  (** User-authored pipeline step before validation and target assignment. *)
  type pipeline_step = {
    step_id : string;
    kind : step_kind;
    depends_on : string list;
    config_json : Yojson.Safe.t option;
  }

  (** User-authored pipeline DAG. *)
  type pipeline_definition = {
    pipeline_id : string;
    steps : pipeline_step list;
  }

  (** Pipeline step after topological ordering and target assignment. *)
  type compiled_pipeline_step = {
    step_id : string;
    kind : step_kind;
    depends_on : string list;
    execution_target : pipeline_execution_target;
    config_json : Yojson.Safe.t option;
  }

  (** Validated pipeline plan. *)
  type compiled_pipeline = {
    pipeline_id : string;
    steps : compiled_pipeline_step list;
  }
end

include Pipeline_types

(** Model-router output types. *)
module Routing_types = struct
  (** Model-router output. *)
  type route_plan = {
    task_type : task_type;
    selected_model : model_family;
    candidates : model_family list;
    packaging_mode : packaging_mode;
  }
end

include Routing_types

(** Workload and manifest-generation types.

    This module is the manifest compiler's contract surface. It is grouped away
    from pipeline/model contracts because it concerns deployment artifacts, not
    runtime data processing. *)
module Workload_types = struct
  (** Container environment variable. *)
  type env_var = {
    name : string;
    value : string;
  }

  (** Whether a container port is reachable from the host. Only the Compose
      target reads it: Kubernetes reaches a port through a Service. *)
  type port_publication =
    | NotPublished  (** reachable only by services on the same network *)
    | PublishedOn of { host_ip : string; host_port : int }
        (** bound to [host_port] on the host address [host_ip] *)

  (** Container port declaration. *)
  type port = {
    port_name : string;
    container_port : int;
    publication : port_publication;
  }

  (** Kubernetes resource requests and limits. *)
  type resources = {
    cpu_request : string;
    cpu_limit : string;
    memory_request : string;
    memory_limit : string;
  }

  (** The command a Compose health check runs inside the container. *)
  type health_test =
    | ExecTest of string list  (** run without a shell: [["CMD", ...]] *)
    | ShellTest of string  (** run by the container's shell: [["CMD-SHELL", ...]] *)

  (** A container health check. Only the Compose target reads it. *)
  type health_check = {
    health_test : health_test;
    interval_seconds : int;
    timeout_seconds : int;
    retries : int;
    start_period_seconds : int;
  }

  (** When a Compose service may start, relative to a service it depends on. *)
  type dependency_condition =
    | ServiceStarted  (** once the other service's container has started *)
    | ServiceHealthy  (** once the other service's health check passes *)
    | ServiceCompletedSuccessfully  (** once the other service has exited with code 0 *)

  (** One Compose [depends_on] entry. *)
  type service_dependency = {
    dependency_service : string;
    dependency_condition : dependency_condition;
  }

  (** One deployable component in a generated workload bundle: a Kubernetes
      object or a Compose service. *)
  type workload_component = {
    name : string;
    image : string;
    kind : workload_kind;
    replicas : int;
    schedule : string option;
    env : env_var list;
    ports : port list;
    args : string list;
    resources : resources;
    generated_resources : workload_kind list;
    service_account_name : string option;
    service_type : string;
    config_map_data : (string * string) list;
    env_files : string list;  (** Compose only: files of [NAME=value] lines read at start *)
    health_check : health_check option;
        (** Compose only; [None] keeps the image's own [HEALTHCHECK] *)
    service_dependencies : service_dependency list;  (** Compose only: [depends_on] *)
  }

  (** The network every service in a Compose file joins. *)
  type compose_network =
    | ProjectNetwork of string  (** declared by this file *)
    | ExternalNetwork of string  (** exists already; this is its real Docker name *)

  (** How a rendered Compose file relates to a project that already runs. *)
  type compose_placement =
    | OwnProject  (** the file is a whole project *)
    | MergedProject
        (** the file is passed with [-f] after the files of the project that
            runs [existing_services] *)

  (** Settings of the Docker Compose target. *)
  type compose_target = {
    compose_placement : compose_placement;
    compose_network : compose_network;
    existing_services : string list;
        (** services the running project already has; new services may depend
            on them only when merged, and may not reuse their names *)
  }

  (** Where the rendered workloads run. *)
  type deployment_target = Kubernetes | Compose of compose_target

  (** Full manifest-compiler input. *)
  type workload_spec = {
    plan_id : string;
    namespace : string;
    components : workload_component list;
    include_services : bool;
    include_config_maps : bool;
    target : deployment_target;
  }

  (** Rendered YAML fragments for one component. *)
  type workload_manifest = {
    component_name : string;
    kind : workload_kind;
    deployment_yaml : string;
    service_yaml : string option;
    config_map_yaml : string option;
    service_account_yaml : string option;
  }

  (** Complete manifest plan including combined YAML. *)
  type workload_plan = {
    plan_id : string;
    namespace : string;
    manifests : workload_manifest list;
    combined_yaml : string;
  }

  (** Why a spec cannot become a Compose file. *)
  type compose_issue_reason =
    | NoServices
    | InvalidNetworkName of string
    | InvalidServiceName of string
    | DuplicateServiceName
    | ServiceNameInUse
    | EmptyImage
    | NoComposeEquivalent of workload_kind
    | UnsupportedReplicas of int
    | InvalidEnvironmentName of string
    | DuplicateEnvironmentName of string
    | InvalidPort of int
    | InvalidHostIp of string
    | HostPortConflict of int
    | EmptyHealthCheck
    | InvalidHealthCheckTiming
    | SelfDependency
    | DuplicateDependency of string
    | DependencyOutsideProject of string
    | UnknownDependency of string
    | DependencyCycle

  (** One reason a spec cannot become a Compose file. *)
  type compose_issue = {
    issue_service : string option;  (** [None]: an issue with the whole spec *)
    issue_reason : compose_issue_reason;
  }

  (** A rendered Compose file, or the issues that stopped it. *)
  type compose_plan = {
    compose_plan_id : string;
    compose_service_names : string list;  (** every component name, in request order *)
    compose_issues : compose_issue list;
    compose_yaml : string option;  (** [None] exactly when [compose_issues] is not empty *)
  }

  (** A plan rendered for the target its spec names. *)
  type target_plan = KubernetesPlan of workload_plan | ComposePlan of compose_plan

  (** Conservative default resources used when callers do not tune a component. *)
  let default_resources =
    {
      cpu_request = "250m";
      cpu_limit = "1";
      memory_request = "256Mi";
      memory_limit = "1Gi";
    }

  (** The Compose target a bare ["compose"] means: its own project, on the
      network [default], with no existing services. *)
  let default_compose_target =
    { compose_placement = OwnProject; compose_network = ProjectNetwork "default"; existing_services = [] }
end

include Workload_types

(** GRAILS-style governance types.

    These types express the "Ethical-Restriction Rails" half of GRAILS
    (Kulkarni and Ramanathan, AIES 2025): the part that decides what protection
    a request needs without ever touching data. Keeping the decision here, in
    the pure planner layer, means a new sensitivity level or a new filtering
    strategy fails to compile until every combination is handled, which a
    string-keyed policy table cannot guarantee.

    The enforcement half (the "Ethical Guard") deliberately lives outside
    OCaml, in the LMA and GMA request paths, because it needs real data, a real
    requester, and somewhere to write an audit record. *)
module Governance_types = struct
  (** How much protection the data itself demands. *)
  type sensitivity = LowSensitivity | MediumSensitivity | HighSensitivity

  (** How far the requester is trusted, derived from a Know-Your-User score. *)
  type trust_level = LowTrust | ModerateTrust | HighTrust

  (** How much is being asked for.

      [ModelUpdateGrain] is this project's extension to the published GRAILS
      granularity set. GRAILS covers cell, row, column, and table, all of which
      are data that can be pointed at and read. A federated round ships none of
      them; it ships a model update, which is not a row but still carries
      patient signal out of the hospital. Treating it as a fifth granularity is
      what lets the same planner govern federated egress. *)
  type granularity = CellGrain | RowGrain | ColumnGrain | TableGrain | ModelUpdateGrain

  (** The concrete protection applied to one field or one outbound update.

      Ordered loosely from least to most protective. [ClipContribution] and
      [AddNoise] are the federated-egress strategies; the remainder are the
      row-oriented strategies GRAILS describes. *)
  type restriction_strategy =
    | AllowFull
    (* Coarsening level, not decimal places: higher is coarser. *)
    | Generalize of int
    | ClipContribution of float
    | AddNoise of float
    | AggregateOnly of int
    | Redact
    | Refuse

  (** Where in the request path the guard is standing.

      A guard only at the API edge is a warning label; in a federated pilot it
      has to stand at all four of these. *)
  type guard_boundary = BeforeRead | BeforeTrain | BeforeSend | BeforeRelease

  (** Overall verdict for one restriction request. *)
  type plan_decision = PermitRequest | NarrowRequest | DenyRequest

  (** One signal feeding the Know-Your-User score. *)
  type kyu_attribute = {
    attribute_id : string;
    attribute_weight : float;
    attribute_verified : bool;
  }

  (** The party asking for data, an update, or a release.

      [requester_kind] carries the federated extension: a requester is not
      always a named human. It can be a peer site or the coordinator itself. *)
  type requester = {
    requester_id : string;
    requester_kind : string;
    affiliation : string option;
    stated_purpose : string option;
    attributes : kyu_attribute list;
    compliance_history : float;
  }

  (** Computed trust for one requester, with the reasoning that produced it. *)
  type kyu_assessment = {
    assessed_requester_id : string;
    kyu_score : float;
    trust : trust_level;
    trust_rationale : string list;
  }

  (** Data-side knowledge: per-field sensitivity plus the rules that cover it.

      This is configuration, not code. Policy changes far more often than the
      framework does. *)
  type data_classification = {
    classification_id : string;
    field_sensitivity : (string * sensitivity) list;
    default_sensitivity : sensitivity;
    regulations : string list;
    minimum_cohort : int;
  }

  (** One request presented to the Restriction Planner. *)
  type restriction_request = {
    request_id : string;
    boundary : guard_boundary;
    requester : requester;
    classification : data_classification;
    requested_fields : string list;
    granularity : granularity;
    cohort_size : int option;
    declared_purpose : string option;
    approved_purposes : string list;
  }

  (** The strategy selected for one requested field. *)
  type field_restriction = {
    restricted_field : string;
    restricted_sensitivity : sensitivity;
    strategy : restriction_strategy;
    restriction_reason : string;
  }

  (** The Restriction Planner's output.

      [filtering_score] is GRAILS' measure of how much protection was actually
      applied, so the amount of filtering can be reported rather than asserted:
      0.0 means nothing was withheld, 1.0 means the request was fully refused. *)
  type restriction_plan = {
    plan_request_id : string;
    plan_boundary : guard_boundary;
    assessment : kyu_assessment;
    plan_granularity : granularity;
    field_restrictions : field_restriction list;
    decision : plan_decision;
    filtering_score : float;
    obligations : string list;
    plan_violations : string list;
  }

  (** What a caller wants to do with a data classification.

      [UsePolicy]: a governance request carries [sent]; [registered] is the
      classification the agent has under that id, if any.
      [RegisterPolicy]: an operator registers [offered] while the agent runs;
      [contributed] is the one an extension gives under that id, if any. *)
  type policy_use =
    | UsePolicy of { registered : data_classification option; sent : data_classification }
    | RegisterPolicy of { contributed : data_classification option; offered : data_classification }

  (** Why a classification may not be used or registered. *)
  type policy_refusal =
    | PolicyNotRegistered  (** The agent has no classification with this id. *)
    | PolicyDiffers  (** The request's classification is not the registered one. *)
    | PolicyContributed  (** An extension gives a different one with this id. *)

  (** The answer: [None] allows the use. The reason is one sentence. *)
  type policy_answer = { policy_refusal : policy_refusal option; policy_reason : string }
end

include Governance_types

(** Federated round-control types.

    Dagents governs the federation; it does not run it. These types describe
    the round contract, who may join, whether aggregation may proceed, and
    whether a candidate may be released. The distributed training protocol
    itself belongs to a specialist runtime such as NVIDIA FLARE, reached
    through an adapter, so nothing here reimplements a federated optimizer.

    The rule these types exist to enforce: aggregation creates a candidate
    model, never an approved clinical release. *)
module Federation_types = struct
  (** What a round is for.

      The recommended pilot order is analytics first, then evaluation, then
      training; the phase is explicit so a study cannot skip ahead silently. *)
  type round_phase = AnalyticsRound | EvaluationRound | TrainingRound

  (** How permitted contributions are combined. *)
  type aggregation_method =
    | FedAvg
    | FedProx of float
    | FedOpt of string
    | SecureAggregation of int

  (** Reasons a round may be halted before it produces a candidate. *)
  type stop_condition =
    | SchemaFailure
    | PrivacyBudgetExceeded
    | UnsafeMetric
    | QuorumNotMet
    | ExcessiveDropout

  (** How one site finished, or failed to finish, a round. *)
  type site_participation = SiteAccepted | SiteCompleted | SiteRejected | SiteFailed | SiteDropped

  (** How a release gate compares an observed metric to its requirement. *)
  type gate_comparison = AtLeast of float | AtMost of float | ImprovesOnBaseline of float

  (** Outcome of one evaluated release gate. *)
  type gate_outcome = GatePassed | GateFailed | GateNotEvaluated

  (** What governance should do with a candidate model. *)
  type release_action = ReleaseCandidate | RequireAnotherRound | RejectCandidate

  (** One site's standing enrolment in a study. *)
  type site_registration = {
    site_id : string;
    site_capabilities : string list;
    site_feature_contract_version : string;
    approved_conditions : string list;
    site_policy_version : string;
    site_cohort_size : int;
    site_enrolled : bool;
  }

  (** The signed round contract distributed to every approved site. *)
  type round_manifest = {
    round_id : string;
    study_id : string;
    condition_id : string;
    phase : round_phase;
    model_version : string;
    model_artifact_digest : string;
    training_code_digest : string;
    feature_contract_version : string;
    privacy_profile : string;
    aggregation : aggregation_method;
    minimum_participants : int;
    minimum_cohort_per_site : int;
    required_capabilities : string list;
    stop_conditions : stop_condition list;
    invited_sites : string list;
  }

  (** One invited site that will not take part, and why. *)
  type site_exclusion = { excluded_site_id : string; exclusion_reason : string }

  (** The compiled, reviewable plan for one round. *)
  type round_plan = {
    plan_round_id : string;
    plan_study_id : string;
    plan_phase : round_phase;
    selected_sites : string list;
    excluded_sites : site_exclusion list;
    quorum_met : bool;
    required_participants : int;
    plan_aggregation : aggregation_method;
    plan_stop_reason : stop_condition option;
    round_digest : string;
  }

  (** What one hospital returns from a round.

      Deliberately minimal: no patient identifier, row, image, note, or
      patient-level prediction has a place in this contract. *)
  type site_result = {
    result_round_id : string;
    result_site_id : string;
    result_job_digest : string;
    participation : site_participation;
    code_verified : bool;
    privacy_checks_passed : bool;
    contributed_examples : int;
    update_norm : float option;
    result_metrics : (string * float) list;
    local_evidence_pointer : string option;
  }

  (** Which sites a readiness check accepts results from.

      [Selected sites] names the sites the round plan selected; a result from
      any other site is rejected and counts toward neither the quorum nor the
      weights. [Unchecked] skips that check, for callers that do not send the
      plan's selection. *)
  type selection = Unchecked | Selected of string list

  (** One contribution that may not enter the aggregate, and why. *)
  type contribution_rejection = { rejected_site_id : string; rejection_reason : string }

  (** Whether aggregation may proceed, and on whose contributions. *)
  type aggregation_readiness = {
    readiness_round_id : string;
    accepted_sites : string list;
    rejected_contributions : contribution_rejection list;
    accepted_examples : int;
    aggregation_permitted : bool;
    readiness_stop_reason : stop_condition option;
    site_weights : (string * float) list;
  }

  (** One condition a candidate must satisfy before it may be released. *)
  type release_gate = {
    gate_id : string;
    gate_metric : string;
    comparison : gate_comparison;
    gate_blocking : bool;
  }

  (** Evaluation of one release gate against the candidate's metrics.

      [threshold] is the value the observed metric was compared with: the
      gate's own value for [AtLeast] and [AtMost], and baseline + margin for
      [ImprovesOnBaseline]. It is [None] only when an improvement gate has no
      baseline metric, because then no threshold exists. *)
  type gate_result = {
    result_gate_id : string;
    outcome : gate_outcome;
    observed : float option;
    threshold : float option;
    gate_detail : string;
  }

  (** The governed verdict on a candidate model.

      A passing decision is a recommendation to a human committee, never an
      automatic deployment. *)
  type release_decision = {
    decision_round_id : string;
    candidate_version : string;
    gate_results : gate_result list;
    action : release_action;
    blocking_failures : string list;
    rollback_version : string option;
  }

  (** Where a model version stands in the registry.

      A version enters the registry once, through the [Registered] or
      [Aggregated] event; every later change of status comes from the model
      lifecycle rule. At most one version is [ModelReleased] at a time. *)
  type model_status = ModelCandidate | ModelReleased | ModelRejected | ModelSuperseded

  (** Where the metrics behind a release decision came from.

      [MetricsFromRounds]: the stored aggregates of the study's own rounds.
      [MetricsFromRequest]: numbers the caller sent with the request.
      [MetricsSourceUnrecorded]: the decision does not say, as with a decision
      stored before the source was recorded. Only [MetricsFromRounds] can lead
      to an approval. *)
  type metrics_source = MetricsFromRounds | MetricsFromRequest | MetricsSourceUnrecorded

  (** The release decision stored with a candidate, as an approval reads it. *)
  type recorded_release_decision = {
    recorded_action : release_action;
    recorded_guard_permitted : bool;
    recorded_metrics_source : metrics_source;
    recorded_baseline_version : string option;
        (** The released version the gates compared the candidate with. *)
    recorded_requester_id : string option;
        (** Who asked for the release. [None] for a decision stored before this was recorded. *)
  }

  (** The status a caller may ask for when it registers a version. *)
  type requested_status = RequestCandidate | RequestReleased

  (** One round's release decision on a version: the six fields a repeated
      [release_evaluated] event is compared on. *)
  type round_decision = {
    decided_round_id : string;
    decided_action : release_action;
    decided_guard_permitted : bool;
    decided_baseline_version : string option;
    decided_metrics_source : metrics_source;
    decided_gate_results : gate_result list;
  }

  (** Who asks to approve a release.

      [NamedApprover]: the name their token was granted under.
      [UnnamedApprover]: the token has no name. [UnnamedApproverAllowed]: it
      has no name, and the operator switched the name check off. *)
  type approver = NamedApprover of string | UnnamedApprover | UnnamedApproverAllowed

  (** Something that happened to one model version, with what the rule needs
      to decide the status changes that follow. *)
  type lifecycle_event =
    | Registered of { requested_status : requested_status; released_version : string option }
        (** A version is stored for the first time. [released_version] is the
            version released now, if any. *)
    | Aggregated of { parent_version : string; parent_status : model_status }
        (** A training round produced the version from [parent_version]. *)
    | ReleaseEvaluated of { status : model_status; action : release_action; guard_permitted : bool }
        (** The release gates and the release Guard decided on the version. *)
    | ReleaseEvaluatedWithStoredDecision of {
        status : model_status;
        new_decision : round_decision;
        stored_decision : round_decision;
      }
        (** The same event, with the decision the version already holds, so a
            retried evaluation of the same round changes nothing. *)
    | ApprovalRequested of {
        status : model_status;
        decision : recorded_release_decision option;
        released_version : string option;
        approver : approver;
      }
        (** A person asked to release the version. *)

  (** One question for the model lifecycle rule: an event on one version. *)
  type lifecycle_request = { lifecycle_version : string; lifecycle_event : lifecycle_event }

  (** A field of a {!round_decision} other than its round id. *)
  type decision_field =
    | DecisionAction
    | DecisionGuardPermitted
    | DecisionBaselineVersion
    | DecisionMetricsSource
    | DecisionGateResults

  (** Why the lifecycle rule refused an event. Each carries what its reason
      names. *)
  type lifecycle_refusal =
    | AlreadyReleased of string  (** The version released now. *)
    | NotCandidate of model_status  (** The version's status. *)
    | NoDecision
    | GatesDecided of release_action  (** What the gates decided instead of release. *)
    | GuardDenied
    | MetricsNotFromRounds  (** The decision's metrics did not come from the rounds. *)
    | BaselineChanged of { checked_against : string option; in_use : string option }
    | ApproverNotNamed
    | RequesterNotRecorded
    | ApproverIsRequester of string  (** The name both have. *)
    | DecisionDiffers of { differing_round_id : string; differing_fields : decision_field list }
        (** The version holds another decision for the same round. The fields
            that differ are in field order. *)

  (** One version moving from one status to another. [from_status] is [None]
      for a version the event adds to the registry. *)
  type status_change = { changed_version : string; from_status : model_status option; to_status : model_status }

  (** The rule's answer: the status changes to apply, or the refusal. *)
  type lifecycle_verdict = LifecycleAllowed of status_change list | LifecycleRefused of lifecycle_refusal

  (** The verdict with a sentence that explains it. *)
  type lifecycle_outcome = { verdict : lifecycle_verdict; lifecycle_reason : string }

  (** Where a stored round stands. The five values are the statuses a round
      record can have in the GMA's store. *)
  type round_status = RoundPlanned | RoundDispatched | RoundCollecting | RoundAggregated | RoundClosed

  (** What recovery knows about one stored round after a restart.

      The clock stays with the caller, so ages are inputs, in seconds.
      [oldest_update_age_seconds] is [None] when no update is stored, and
      [update_max_age_seconds] is [None] when updates have no age limit. *)
  type round_recovery_request = {
    recovery_status : round_status;
    recovery_phase : round_phase;
    record_readable : bool;  (** Whether the stored record can be read. *)
    updates_kept : bool;  (** Whether the round's training updates survive a restart. *)
    candidate_registered : bool;  (** Whether this round's candidate is in the model registry. *)
    oldest_update_age_seconds : float option;
    update_max_age_seconds : float option;
  }

  (** Why recovery closes a round. *)
  type recovery_close_reason = UnreadableRecord | DispatchInterrupted | UpdatesNotKept | UpdatesExpired

  (** What recovery does with one round. *)
  type recovery_verdict = KeepRound | CloseRound of recovery_close_reason

  (** The verdict with a sentence that explains it. *)
  type round_recovery = { recovery_verdict : recovery_verdict; recovery_message : string }

  (** What a site does for a round's phase. *)
  type job_task = ProfileTask | EvaluateTask | TrainTask

  (** What the site can say about the kind of the job's model. *)
  type model_runtime =
    | UnknownKind  (** No extension of the site contributes the kind. *)
    | InvalidParameters of string  (** The kind refused the parameters, and why. *)
    | KnownKind of { parameter_digest : string; code_digest : string; trainable : bool }
        (** The digests the site computed for the parameters and for the code it runs. *)

  (** The model a job carries, as the site read it. *)
  type job_model =
    | ModelNotChecked
        (** The caller checks no model: a worker that an application runs with
            its own runner. *)
    | ModelMissing
    | ModelMalformed
    | ModelGiven of { given_version : string; given_digest : string; given_kind : string; runtime : model_runtime }

  (** Whether the site accepted the job it is asked to run. *)
  type job_acceptance = ThisJobAccepted | AnotherJobAccepted | NoJobAccepted

  (** What the coordinator asks of the site. *)
  type job_step =
    | OfferJob of { already_offered : bool }  (** Take the job, or refuse it. *)
    | RunJob of job_acceptance  (** Run a job the site accepted. *)

  (** One job and what the site knows about it. [None] in
      [serving_condition], [site_has_label] or [site_digest] means the caller
      does not state it, and the check that reads it is not made. *)
  type job_request = {
    job_step : job_step;
    job_round_id : string;
    job_site_id : string;
    job_task : job_task;
    job_digest : string;  (** The round digest the coordinator sent. *)
    job_fields : string list;  (** The fields the job asks for. *)
    job_manifest : round_manifest;
    job_model : job_model;
    serving_site : string;
    serving_condition : string option;
    serving_contract_version : string;
    site_approved_fields : string list;  (** Empty: the site states no list. *)
    site_has_label : bool option;
    site_digest : string option;  (** A round digest the site was given by another route. *)
  }

  (** Why the site refuses a job. Each carries what its reason names. *)
  type job_refusal =
    | JobAlreadyOffered
    | JobNotAccepted
    | JobDiffers
    | JobForAnotherSite
    | JobRoundIdDiffers
    | JobForAnotherCondition of string  (** The condition the site serves. *)
    | JobTaskDiffers
    | JobModelMalformed
    | JobModelMissing
    | JobModelVersionDiffers of string
    | JobModelDigestDiffers
    | JobModelKindUnknown of string
    | JobParametersInvalid of string
    | JobParametersDiffer
    | JobCodeDiffers of string  (** The model kind. *)
    | JobModelNotTrainable of { untrainable_version : string; untrainable_kind : string }
    | JobNeedsLabel of string option  (** The condition the site serves. *)
    | JobDigestDiffers
    | JobContractDiffers
    | JobFieldsNotApproved

  (** The answer about one job. [permitted_fields] are the fields the job may
      touch: what it asks for, narrowed to what the site approved. Empty for a
      permitted job means that neither side named a field. *)
  type job_answer = {
    job_refusal : job_refusal option;
    job_reason : string;
    digest_verified : bool;  (** Whether the job's digest is the one computed from its manifest. *)
    permitted_fields : string list;
  }

  (** A round as the coordinator stores it. *)
  type stored_round = {
    stored_status : round_status;
    stored_phase : round_phase;
    stored_discard_reason : string option;
    stored_selected_sites : string list;
    stored_digest : string;
    stored_decided : bool;  (** Whether it holds a release decision. *)
  }

  (** What a release evaluation names, next to what the rounds hold. *)
  type release_subject = {
    asked_candidate : string;
    produced_candidate : string option;  (** The candidate the round produced. *)
    asked_condition : string;
    round_condition : string;
    measured : (string * string) option;
        (** The metrics round and the model version it measured. *)
  }

  (** A step someone asks for on a round. *)
  type round_step =
    | DispatchRound of { being_dispatched : bool }
    | PostResult of { posting_site : string; collecting_engine : string option }
        (** [collecting_engine] names the engine when it collects every result itself. *)
    | StoreUpdate of {
        uploading_site : string;
        upload_digest : string;
        already_stored : bool;
        update_kind : string;
        kind_trainable : bool;
      }
    | AggregateRound
    | DecideRelease of release_subject option

  (** Why a step is refused. *)
  type step_refusal =
    | RoundIdUsed
    | RoundBeingDispatched
    | SiteNotSelected of string
    | RoundFinished of round_status
    | EngineCollectsResults of string
    | NotATrainingRound of round_phase
    | RoundDiscarded of string
    | UploadDigestDiffers
    | UpdateKindNotTrainable of string
    | UpdateAlreadyStored of string
    | NotTheRoundsCandidate of string
    | AnotherCondition of { condition_of_round : string; condition_asked : string }
    | MetricsOfAnotherModel of { metrics_round : string; measured_version : string; candidate_asked : string }
    | AlreadyDecided

  (** The answer about one step: [None] permits it. *)
  type step_answer = { step_refusal : step_refusal option; step_reason : string }
end

include Federation_types

(** Convert extraction strategy variants to stable API strings. *)
let string_of_extraction_strategy = function
  | Tabular -> "tabular"
  | TimeSeries -> "time_series"
  | Text -> "text"
  | Hybrid -> "hybrid"

(** Convert scope variants to stable API strings. *)
let string_of_scope_kind = function
  | Source -> "source"
  | Assimilated -> "assimilated"

(** Convert model-family variants to stable API strings. *)
let string_of_model_family = function
  | Autoencoder -> "autoencoder"
  | VariationalAutoencoder -> "variational_autoencoder"
  | Gru -> "gru"
  | Lstm -> "lstm"
  | NaiveBayes -> "naive_bayes"
  | Transformer -> "transformer"
  | RandomForest -> "random_forest"
  | Xgboost -> "xgboost"
  | Linear -> "linear"
  | Custom -> "custom"

(** Convert pipeline-step variants to stable API strings. *)
let string_of_step_kind = function
  | EnrichContext -> "enrich_context"
  | FilterItems -> "filter_items"
  | SummarizeItems -> "summarize_items"
  | ProjectFields -> "project_fields"
  | ProfileDataset -> "profile_dataset"
  | RunModelJob -> "run_model_job"

(** Convert workload-kind variants to Kubernetes-style strings. *)
let string_of_workload_kind = function
  | Deployment -> "Deployment"
  | Job -> "Job"
  | CronJob -> "CronJob"
  | Service -> "Service"
  | ConfigMap -> "ConfigMap"
  | ServiceAccount -> "ServiceAccount"

(** Convert job-status variants to stable API strings. *)
let string_of_job_status = function
  | Queued -> "queued"
  | Running -> "running"
  | Completed -> "completed"
  | Failed -> "failed"
  | Cancelled -> "cancelled"

(** Convert packaging-mode variants to stable API strings. *)
let string_of_packaging_mode = function
  | InlineServiceCall -> "inline_service_call"
  | KubernetesJobExecution -> "kubernetes_job"
  | LongRunningDeployment -> "long_running_deployment"

(** Convert source-kind variants to stable API strings. *)
let string_of_source_kind = function
  | Inline -> "inline"
  | Postgres -> "postgres"
  | Mongodb -> "mongodb"
  | ObjectStorage -> "object_storage"

(** Convert quality-severity variants to stable API strings. *)
let string_of_quality_severity = function
  | Info -> "info"
  | Warning -> "warning"
  | Error -> "error"

(** Convert quality-operator variants to compact display/API strings. *)
let string_of_quality_operator = function
  | NonNull -> "non_null"
  | Unique -> "unique"
  | MinValue value -> "min_value:" ^ string_of_float value
  | MaxValue value -> "max_value:" ^ string_of_float value
  | RegexMatch pattern -> "regex_match:" ^ pattern
  | AllowedValues values -> "allowed_values:" ^ String.concat "," values

(** Convert partition strategies to compact display/API strings. *)
let string_of_partition_strategy = function
  | SinglePartition -> "single"
  | FixedSize size -> "fixed_size:" ^ string_of_int size
  | HashPartition (field, partitions) -> "hash:" ^ field ^ ":" ^ string_of_int partitions
  | TimeWindow (field, window) -> "time_window:" ^ field ^ ":" ^ window

(** Convert pipeline execution targets to stable API strings. *)
let string_of_execution_target = function
  | LocalProcess -> "local_process"
  | PythonService -> "python_service"
  | KubernetesJobTarget -> "kubernetes_job"

(** Parse stable API strings into extraction strategy variants. *)
let extraction_strategy_of_string = function
  | "tabular" -> Tabular
  | "time_series" -> TimeSeries
  | "text" -> Text
  | "hybrid" -> Hybrid
  | value -> invalid_arg ("Unknown extraction strategy: " ^ value)

(** Parse stable API strings into model-family variants. *)
let model_family_of_string = function
  | "autoencoder" -> Autoencoder
  | "variational_autoencoder" -> VariationalAutoencoder
  | "gru" -> Gru
  | "lstm" -> Lstm
  | "naive_bayes" -> NaiveBayes
  | "transformer" -> Transformer
  | "random_forest" -> RandomForest
  | "xgboost" -> Xgboost
  | "linear" -> Linear
  | "custom" -> Custom
  | value -> invalid_arg ("Unknown model family: " ^ value)

(** Parse stable API strings into pipeline-step variants. *)
let step_kind_of_string = function
  | "enrich_context" -> EnrichContext
  | "filter_items" -> FilterItems
  | "summarize_items" -> SummarizeItems
  | "project_fields" -> ProjectFields
  | "profile_dataset" -> ProfileDataset
  | "run_model_job" -> RunModelJob
  | value -> invalid_arg ("Unknown step kind: " ^ value)

(** Parse Kubernetes-style or lowercase strings into workload-kind variants. *)
let workload_kind_of_string = function
  | "Deployment" | "deployment" -> Deployment
  | "Job" | "job" -> Job
  | "CronJob" | "cronjob" | "cron_job" -> CronJob
  | "Service" | "service" -> Service
  | "ConfigMap" | "configmap" | "config_map" -> ConfigMap
  | "ServiceAccount" | "serviceaccount" | "service_account" -> ServiceAccount
  | value -> invalid_arg ("Unknown workload kind: " ^ value)

(** Parse stable API strings into source-kind variants. *)
let source_kind_of_string = function
  | "inline" -> Inline
  | "postgres" -> Postgres
  | "mongodb" -> Mongodb
  | "object_storage" -> ObjectStorage
  | value -> invalid_arg ("Unknown source kind: " ^ value)

(** Parse stable API strings into quality-severity variants. *)
let quality_severity_of_string = function
  | "info" -> Info
  | "warning" -> Warning
  | "error" -> Error
  | value -> invalid_arg ("Unknown quality severity: " ^ value)


(** Convert a sensitivity level to its stable JSON/API string. *)
let string_of_sensitivity = function
  | LowSensitivity -> "low"
  | MediumSensitivity -> "medium"
  | HighSensitivity -> "high"

(** Convert a trust level to its stable JSON/API string. *)
let string_of_trust_level = function
  | LowTrust -> "low"
  | ModerateTrust -> "moderate"
  | HighTrust -> "high"

(** Convert a request granularity to its stable JSON/API string. *)
let string_of_granularity = function
  | CellGrain -> "cell"
  | RowGrain -> "row"
  | ColumnGrain -> "column"
  | TableGrain -> "table"
  | ModelUpdateGrain -> "model_update"

(** Convert a guard boundary to its stable JSON/API string. *)
let string_of_guard_boundary = function
  | BeforeRead -> "before_read"
  | BeforeTrain -> "before_train"
  | BeforeSend -> "before_send"
  | BeforeRelease -> "before_release"

(** Convert a restriction strategy to its stable JSON/API string.

    Parameterized strategies keep their parameter in the string so an audit
    record shows the bound that was applied, not only the strategy name. *)
let string_of_restriction_strategy = function
  | AllowFull -> "allow_full"
  | Generalize precision -> Printf.sprintf "generalize:%d" precision
  | AddNoise scale -> Printf.sprintf "add_noise:%g" scale
  | ClipContribution bound -> Printf.sprintf "clip_contribution:%g" bound
  | AggregateOnly minimum -> Printf.sprintf "aggregate_only:%d" minimum
  | Redact -> "redact"
  | Refuse -> "refuse"

(** Convert a plan decision to its stable JSON/API string. *)
let string_of_plan_decision = function
  | PermitRequest -> "permit"
  | NarrowRequest -> "narrow"
  | DenyRequest -> "deny"

(** Convert a round phase to its stable JSON/API string. *)
let string_of_round_phase = function
  | AnalyticsRound -> "analytics"
  | EvaluationRound -> "evaluation"
  | TrainingRound -> "training"

(** Convert an aggregation method to its stable JSON/API string. *)
let string_of_aggregation_method = function
  | FedAvg -> "fedavg"
  | FedProx mu -> Printf.sprintf "fedprox:%g" mu
  | FedOpt optimizer -> "fedopt:" ^ optimizer
  | SecureAggregation threshold -> Printf.sprintf "secure_aggregation:%d" threshold

(** Convert a stop condition to its stable JSON/API string. *)
let string_of_stop_condition = function
  | SchemaFailure -> "schema_failure"
  | PrivacyBudgetExceeded -> "privacy_budget_exceeded"
  | UnsafeMetric -> "unsafe_metric"
  | QuorumNotMet -> "quorum_not_met"
  | ExcessiveDropout -> "excessive_dropout"

(** Convert a site participation state to its stable JSON/API string. *)
let string_of_site_participation = function
  | SiteAccepted -> "accepted"
  | SiteCompleted -> "completed"
  | SiteRejected -> "rejected"
  | SiteFailed -> "failed"
  | SiteDropped -> "dropped"

(** Convert a gate outcome to its stable JSON/API string. *)
let string_of_gate_outcome = function
  | GatePassed -> "passed"
  | GateFailed -> "failed"
  | GateNotEvaluated -> "not_evaluated"

(** Convert a release action to its stable JSON/API string. *)
let string_of_release_action = function
  | ReleaseCandidate -> "release"
  | RequireAnotherRound -> "another_round"
  | RejectCandidate -> "reject"

(** Convert a gate comparison to a display/API string. *)
let string_of_gate_comparison = function
  | AtLeast threshold -> Printf.sprintf "at_least:%g" threshold
  | AtMost threshold -> Printf.sprintf "at_most:%g" threshold
  | ImprovesOnBaseline margin -> Printf.sprintf "improves_on_baseline:%g" margin

(** Parse stable API strings into sensitivity variants. *)
let sensitivity_of_string = function
  | "low" -> LowSensitivity
  | "medium" -> MediumSensitivity
  | "high" -> HighSensitivity
  | value -> invalid_arg ("Unknown sensitivity: " ^ value)

(** Parse stable API strings into trust-level variants. *)
let trust_level_of_string = function
  | "low" -> LowTrust
  | "moderate" -> ModerateTrust
  | "high" -> HighTrust
  | value -> invalid_arg ("Unknown trust level: " ^ value)

(** Parse stable API strings into granularity variants. *)
let granularity_of_string = function
  | "cell" -> CellGrain
  | "row" -> RowGrain
  | "column" -> ColumnGrain
  | "table" -> TableGrain
  | "model_update" -> ModelUpdateGrain
  | value -> invalid_arg ("Unknown granularity: " ^ value)

(** Parse stable API strings into guard-boundary variants. *)
let guard_boundary_of_string = function
  | "before_read" -> BeforeRead
  | "before_train" -> BeforeTrain
  | "before_send" -> BeforeSend
  | "before_release" -> BeforeRelease
  | value -> invalid_arg ("Unknown guard boundary: " ^ value)

(** Parse stable API strings into round-phase variants. *)
let round_phase_of_string = function
  | "analytics" -> AnalyticsRound
  | "evaluation" -> EvaluationRound
  | "training" -> TrainingRound
  | value -> invalid_arg ("Unknown round phase: " ^ value)

(** Parse stable API strings into stop-condition variants. *)
let stop_condition_of_string = function
  | "schema_failure" -> SchemaFailure
  | "privacy_budget_exceeded" -> PrivacyBudgetExceeded
  | "unsafe_metric" -> UnsafeMetric
  | "quorum_not_met" -> QuorumNotMet
  | "excessive_dropout" -> ExcessiveDropout
  | value -> invalid_arg ("Unknown stop condition: " ^ value)

(** Parse stable API strings into site-participation variants. *)
let site_participation_of_string = function
  | "accepted" -> SiteAccepted
  | "completed" -> SiteCompleted
  | "rejected" -> SiteRejected
  | "failed" -> SiteFailed
  | "dropped" -> SiteDropped
  | value -> invalid_arg ("Unknown site participation: " ^ value)

(** Convert a model status to its stable JSON/API string. *)
let string_of_model_status = function
  | ModelCandidate -> "candidate"
  | ModelReleased -> "released"
  | ModelRejected -> "rejected"
  | ModelSuperseded -> "superseded"

(** Convert a metrics source to its stable JSON/API string. *)
let string_of_metrics_source = function
  | MetricsFromRounds -> "rounds"
  | MetricsFromRequest -> "request"
  | MetricsSourceUnrecorded -> "unrecorded"

(** Convert a lifecycle refusal to its stable JSON/API kind, without its details. *)
let string_of_lifecycle_refusal = function
  | AlreadyReleased _ -> "already_released"
  | NotCandidate _ -> "not_candidate"
  | NoDecision -> "no_decision"
  | GatesDecided _ -> "gates_decided"
  | GuardDenied -> "guard_denied"
  | MetricsNotFromRounds -> "metrics_not_from_rounds"
  | BaselineChanged _ -> "baseline_changed"
  | ApproverNotNamed -> "approver_not_named"
  | RequesterNotRecorded -> "requester_not_recorded"
  | ApproverIsRequester _ -> "approver_is_requester"
  | DecisionDiffers _ -> "decision_differs"

(** Convert a decision field to its snake_case name, as a reason names it. *)
let string_of_decision_field = function
  | DecisionAction -> "action"
  | DecisionGuardPermitted -> "guard_permitted"
  | DecisionBaselineVersion -> "baseline_version"
  | DecisionMetricsSource -> "metrics_source"
  | DecisionGateResults -> "gate_results"

(** Parse stable API strings into gate-outcome variants. *)
let gate_outcome_of_string = function
  | "passed" -> GatePassed
  | "failed" -> GateFailed
  | "not_evaluated" -> GateNotEvaluated
  | value -> invalid_arg ("Unknown gate outcome: " ^ value)

(** Convert a round status to its stable JSON/API string. *)
let string_of_round_status = function
  | RoundPlanned -> "planned"
  | RoundDispatched -> "dispatched"
  | RoundCollecting -> "collecting"
  | RoundAggregated -> "aggregated"
  | RoundClosed -> "closed"

(** Parse stable API strings into round-status variants. *)
let round_status_of_string = function
  | "planned" -> RoundPlanned
  | "dispatched" -> RoundDispatched
  | "collecting" -> RoundCollecting
  | "aggregated" -> RoundAggregated
  | "closed" -> RoundClosed
  | value -> invalid_arg ("Unknown round status: " ^ value)

(** Convert a recovery close reason to its stable JSON/API string. *)
let string_of_recovery_close_reason = function
  | UnreadableRecord -> "unreadable_record"
  | DispatchInterrupted -> "dispatch_interrupted"
  | UpdatesNotKept -> "updates_not_kept"
  | UpdatesExpired -> "updates_expired"

(** Convert a recovery verdict to its stable JSON/API string, without its reason. *)
let string_of_recovery_verdict = function KeepRound -> "keep" | CloseRound _ -> "close"

(** Convert a policy refusal to its stable JSON/API string. *)
let string_of_policy_refusal = function
  | PolicyNotRegistered -> "not_registered"
  | PolicyDiffers -> "differs_from_registered"
  | PolicyContributed -> "contributed_by_extension"

(** Convert a job task to its stable JSON/API string. *)
let string_of_job_task = function ProfileTask -> "profile" | EvaluateTask -> "evaluate" | TrainTask -> "train"

(** Parse stable API strings into job-task variants. *)
let job_task_of_string = function
  | "profile" -> ProfileTask
  | "evaluate" -> EvaluateTask
  | "train" -> TrainTask
  | value -> invalid_arg ("Unknown job task: " ^ value)

(** Convert a job refusal to its stable JSON/API kind, without its details. *)
let string_of_job_refusal = function
  | JobAlreadyOffered -> "already_offered"
  | JobNotAccepted -> "not_accepted"
  | JobDiffers -> "job_differs"
  | JobForAnotherSite -> "another_site"
  | JobRoundIdDiffers -> "round_id_differs"
  | JobForAnotherCondition _ -> "another_condition"
  | JobTaskDiffers -> "task_differs"
  | JobModelMalformed -> "model_malformed"
  | JobModelMissing -> "model_missing"
  | JobModelVersionDiffers _ -> "model_version_differs"
  | JobModelDigestDiffers -> "model_digest_differs"
  | JobModelKindUnknown _ -> "model_kind_unknown"
  | JobParametersInvalid _ -> "parameters_invalid"
  | JobParametersDiffer -> "parameters_differ"
  | JobCodeDiffers _ -> "code_differs"
  | JobModelNotTrainable _ -> "model_not_trainable"
  | JobNeedsLabel _ -> "label_missing"
  | JobDigestDiffers -> "digest_differs"
  | JobContractDiffers -> "contract_differs"
  | JobFieldsNotApproved -> "fields_not_approved"

(** Convert a step refusal to its stable JSON/API kind, without its details. *)
let string_of_step_refusal = function
  | RoundIdUsed -> "round_id_used"
  | RoundBeingDispatched -> "being_dispatched"
  | SiteNotSelected _ -> "site_not_selected"
  | RoundFinished _ -> "round_finished"
  | EngineCollectsResults _ -> "engine_collects_results"
  | NotATrainingRound _ -> "not_a_training_round"
  | RoundDiscarded _ -> "round_discarded"
  | UploadDigestDiffers -> "digest_differs"
  | UpdateKindNotTrainable _ -> "model_not_trainable"
  | UpdateAlreadyStored _ -> "update_already_stored"
  | NotTheRoundsCandidate _ -> "not_the_candidate"
  | AnotherCondition _ -> "another_condition"
  | MetricsOfAnotherModel _ -> "metrics_of_another_model"
  | AlreadyDecided -> "already_decided"

(** Parse stable API strings into release-action variants. *)
let release_action_of_string = function
  | "release" -> ReleaseCandidate
  | "another_round" -> RequireAnotherRound
  | "reject" -> RejectCandidate
  | value -> invalid_arg ("Unknown release action: " ^ value)

(** Parse stable API strings into model-status variants. *)
let model_status_of_string = function
  | "candidate" -> ModelCandidate
  | "released" -> ModelReleased
  | "rejected" -> ModelRejected
  | "superseded" -> ModelSuperseded
  | value -> invalid_arg ("Unknown model status: " ^ value)

(** Parse stable API strings into metrics-source variants. *)
let metrics_source_of_string = function
  | "rounds" -> MetricsFromRounds
  | "request" -> MetricsFromRequest
  | "unrecorded" -> MetricsSourceUnrecorded
  | value -> invalid_arg ("Unknown metrics source: " ^ value)

(** Parse the status a registration asks for. A version starts as a candidate
    or, when nothing is released, as the release; it never starts rejected or
    superseded. *)
let requested_status_of_string = function
  | "candidate" -> RequestCandidate
  | "released" -> RequestReleased
  | value -> invalid_arg ("Unknown requested status: " ^ value ^ "; a version is registered as candidate or released")

(** Convert a Compose dependency condition to the word Compose uses. *)
let string_of_dependency_condition = function
  | ServiceStarted -> "service_started"
  | ServiceHealthy -> "service_healthy"
  | ServiceCompletedSuccessfully -> "service_completed_successfully"

(** Parse the word Compose uses for a dependency condition. *)
let dependency_condition_of_string = function
  | "service_started" -> ServiceStarted
  | "service_healthy" -> ServiceHealthy
  | "service_completed_successfully" -> ServiceCompletedSuccessfully
  | value -> invalid_arg ("Unknown dependency condition: " ^ value)

(** The stable code and value of a Compose issue.

    The code is the issue's snake_case name. The value is the constructor's
    payload as text, or [None] when it has none. JSON output, the CLI and the
    core-service fallback renderer all use these codes, and core-service's
    tests read this match to check that its list of codes is the same. *)
let compose_issue_code_and_value = function
  | NoServices -> ("no_services", None)
  | InvalidNetworkName name -> ("invalid_network_name", Some name)
  | InvalidServiceName name -> ("invalid_service_name", Some name)
  | DuplicateServiceName -> ("duplicate_service_name", None)
  | ServiceNameInUse -> ("service_name_in_use", None)
  | EmptyImage -> ("empty_image", None)
  | NoComposeEquivalent kind -> ("no_compose_equivalent", Some (string_of_workload_kind kind))
  | UnsupportedReplicas replicas -> ("unsupported_replicas", Some (string_of_int replicas))
  | InvalidEnvironmentName name -> ("invalid_environment_name", Some name)
  | DuplicateEnvironmentName name -> ("duplicate_environment_name", Some name)
  | InvalidPort port -> ("invalid_port", Some (string_of_int port))
  | InvalidHostIp host_ip -> ("invalid_host_ip", Some host_ip)
  | HostPortConflict port -> ("host_port_conflict", Some (string_of_int port))
  | EmptyHealthCheck -> ("empty_health_check", None)
  | InvalidHealthCheckTiming -> ("invalid_health_check_timing", None)
  | SelfDependency -> ("self_dependency", None)
  | DuplicateDependency name -> ("duplicate_dependency", Some name)
  | DependencyOutsideProject name -> ("dependency_outside_project", Some name)
  | UnknownDependency name -> ("unknown_dependency", Some name)
  | DependencyCycle -> ("dependency_cycle", None)
