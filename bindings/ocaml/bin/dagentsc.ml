(** Dagents compiler CLI.

    This binary exposes the OCaml functional kernels from the command line so
    demo scripts and service prototypes can compile manifests, compile
    pipelines, route models, profile datasets, validate sources, evaluate
    quality rules, and apply transforms.

    The CLI is intentionally thin: it parses arguments/JSON, delegates planning
    to library modules, and prints text or JSON output. It does not perform
    cluster deployment, database I/O, or model execution. *)

open Dagents_common_ir

(** Read all bytes from an input channel.

    Inputs:
    - [channel]: usually [stdin] or an opened file channel.

    Output:
    - [string]: full channel contents.

    Example test case:
    {[
      (* With stdin containing "{}", [read_all stdin] returns "{}". *)
    ]} *)
let read_all channel =
  let buffer = Buffer.create 1024 in
  (try
     while true do
       Buffer.add_channel buffer channel 1024
     done
   with End_of_file -> ());
  Buffer.contents buffer

(** Print supported command shapes and terminate with a non-zero exit.

    Output: does not return; exits the process with code 1. *)
let usage () =
  prerr_endline "Usage:";
  prerr_endline "  dagentsc manifest compile [--input <file|->] [--target kubernetes|compose] [--output yaml|json]";
  prerr_endline "  dagentsc pipeline compile [--input <file|->] [--output text|json]";
  prerr_endline "  dagentsc model route [--task <task>] [--output text|json]";
  prerr_endline "  dagentsc dataset profile [--scope-id <id>] [--output text|json]";
  prerr_endline "  dagentsc dataset source validate|metadata|extract [--input <file|->]";
  prerr_endline "  dagentsc dataset schema validate [--records <file|->] [--contract <file>]";
  prerr_endline "  dagentsc dataset quality evaluate [--records <file|->] [--rules <file>]";
  prerr_endline "  dagentsc dataset transform compile|apply [--records <file|->] [--operations <file>]";
  prerr_endline "  dagentsc governance restrict [--input <file|->]";
  prerr_endline "  dagentsc governance assess [--input <file|->]";
  prerr_endline "  dagentsc governance policy [--input <file|->]";
  prerr_endline "  dagentsc federation round plan [--input <file|->]";
  prerr_endline "  dagentsc federation round digest [--input <file|->]";
  prerr_endline "  dagentsc federation round step [--input <file|->]";
  prerr_endline "  dagentsc federation round recover [--input <file|->]";
  prerr_endline "  dagentsc federation job check [--input <file|->]";
  prerr_endline "  dagentsc federation aggregate readiness [--input <file|->]";
  prerr_endline "  dagentsc federation release evaluate [--input <file|->]";
  prerr_endline "  dagentsc federation model lifecycle [--input <file|->]";
  exit 1

(** Read a flag value from the command-line argument list.

    Inputs:
    - [flag]: flag name such as ["--output"].
    - [args]: command arguments after the top-level command words.
    - [default]: value returned when the flag is absent.

    Output: flag value or [default]. *)
let arg_value flag args default =
  let rec loop = function
    | [] -> default
    | key :: value :: rest when key = flag -> value
    | _ :: rest -> loop rest
  in
  loop args

(** Parse a comma-separated dependency list from [--step] shorthand. *)
let split_dependencies raw =
  if raw = "" then [] else String.split_on_char ',' raw

(** Interpret a CLI payload as a JSON object's fields. *)
let object_fields (json : Yojson.Safe.t) =
  match json with
  | `Assoc fields -> fields
  | _ -> invalid_arg "Expected a JSON object payload"

(** Read a required object-valued field from a CLI payload. *)
let assoc_field name fields =
  match List.assoc_opt name fields with
  | Some value -> value
  | None -> invalid_arg ("Missing JSON field: " ^ name)

(** Read the generic [--input] JSON payload from stdin or a file. *)
let read_json_input args =
  let input = arg_value "--input" args "-" in
  if input = "-" then Yojson.Safe.from_string (read_all stdin) else Yojson.Safe.from_file input

(** Parse a compact pipeline step declaration.

    Inputs:
    - [raw]: ["step_id:kind"] or ["step_id:kind:dep1,dep2"].

    Output:
    - [pipeline_step] with no config JSON.

    Raises:
    - [Invalid_argument] when the compact format is malformed. *)
let parse_step raw =
  match String.split_on_char ':' raw with
  | [ step_id; kind; deps ] ->
      { step_id; kind = step_kind_of_string kind; depends_on = split_dependencies deps; config_json = None }
  | [ step_id; kind ] ->
      { step_id; kind = step_kind_of_string kind; depends_on = []; config_json = None }
  | _ -> invalid_arg ("Invalid --step format: " ^ raw)

(** Pretty-print JSON output with a trailing newline for shell use. *)
let output_json json =
  Yojson.Safe.pretty_to_channel stdout json;
  print_newline ()

(** The exit code of [manifest compile --output yaml] for a Compose spec with
    issues. Docker Compose refuses a file of comments only when it is the sole
    [-f] file; after a project's own file it merges the comments as nothing and
    starts no new service. A non-zero exit stops a script before that. *)
let compose_issues_exit_code = 3

(** Print a Compose plan's issues as YAML comments, for [--output yaml].

    The service name and the value are escaped, so a newline in either cannot
    end the comment and start a line of YAML. *)
let print_compose_issues (plan : compose_plan) =
  print_endline "# No Compose file: the spec has issues.";
  List.iter
    (fun (issue : compose_issue) ->
      let code, value = compose_issue_code_and_value issue.issue_reason in
      let where = match issue.issue_service with Some name -> String.escaped name | None -> "spec" in
      let value = match value with Some text -> " " ^ String.escaped text | None -> "" in
      print_endline ("# " ^ where ^ ": " ^ code ^ value))
    plan.compose_issues

(** Handle [dagentsc manifest compile].

    Renders a workload spec as Kubernetes YAML or as one Docker Compose file.
    With [--input], the spec is JSON from a file or standard input, and its
    [target] key chooses the target; [--target] is then an error. Without
    [--input], the handler builds one demo component from flags, and
    [--target] chooses the target.

    Output: the YAML by default, or the plan as JSON with [--output json].
    For a Compose spec with issues, the JSON output lists the issues with a
    null [composeYaml] and exits with code 0, because the plan is the answer.
    The YAML output is one comment line per issue and exits with code 3, so
    that [dagentsc ... > file && docker compose -f project.yml -f file up -d]
    stops instead of merging an empty file into the project. *)
let manifest_compile args =
  let output = arg_value "--output" args "yaml" in
  let target_name = arg_value "--target" args "kubernetes" in
  (* Accept a full JSON workload spec for service-like callers, while keeping a
     flag-only path for live demos. *)
  let spec =
    if List.mem "--input" args then
      if List.mem "--target" args then invalid_arg "--target is read only without --input; set the input's target key"
      else Json_codec.workload_spec_of_yojson (read_json_input args)
    else
      let namespace = arg_value "--namespace" args "dagents" in
      let plan_id = arg_value "--plan-id" args "dagents-plan" in
      let name = arg_value "--name" args "component" in
      let image = arg_value "--image" args "ghcr.io/example/component:latest" in
      let kind = workload_kind_of_string (arg_value "--kind" args "Deployment") in
      let target =
        match target_name with
        | "kubernetes" -> Kubernetes
        | "compose" -> Compose default_compose_target
        | value -> invalid_arg ("Unknown deployment target: " ^ value)
      in
      {
        plan_id;
        namespace;
        include_services = true;
        include_config_maps = true;
        target;
        components =
          [
            {
              name;
              image;
              kind;
              replicas = 1;
              schedule = None;
              env = [];
              ports = [ { port_name = "http"; container_port = 8080; publication = NotPublished } ];
              args = [];
              resources = default_resources;
              generated_resources = [];
              service_account_name = None;
              service_type = "ClusterIP";
              config_map_data = [];
              env_files = [];
              health_check = None;
              service_dependencies = [];
            };
          ];
      }
  in
  match Dagents_manifest_compiler.compile_for_target spec with
  | KubernetesPlan plan ->
      if output = "json" then output_json (Json_codec.yojson_of_workload_plan plan)
      else print_endline plan.combined_yaml
  | ComposePlan plan -> (
      if output = "json" then output_json (Json_codec.yojson_of_compose_plan plan)
      else
        match plan.compose_yaml with
        | Some yaml -> print_endline yaml
        | None ->
            print_compose_issues plan;
            exit compose_issues_exit_code)

(** Handle [dagentsc pipeline compile].

    Inputs: pipeline JSON via [--input] or repeated compact [--step] flags.
    Output: text step listing by default, JSON when requested. *)
let pipeline_compile args =
  let definition =
    if List.mem "--input" args then Json_codec.pipeline_definition_of_yojson (read_json_input args)
    else
      let pipeline_id = arg_value "--pipeline-id" args "pipeline" in
      (* Preserve command-line step order before the compiler topologically
         orders dependencies. *)
      let rec collect_steps acc = function
        | [] -> List.rev acc
        | "--step" :: raw :: rest -> collect_steps (parse_step raw :: acc) rest
        | _ :: rest -> collect_steps acc rest
      in
      { pipeline_id; steps = collect_steps [] args }
  in
  let pipeline = Dagents_pipeline_compiler.compile definition in
  if arg_value "--output" args "text" = "json" then
    output_json (Json_codec.yojson_of_pipeline pipeline)
  else List.iter (fun step -> print_endline (step.step_id ^ ":" ^ string_of_step_kind step.kind)) pipeline.steps

(** Handle [dagentsc model route].

    This command uses a small built-in profile so a demo can show routing
    behavior without needing an external dataset file. *)
let model_route args =
  let task =
    match arg_value "--task" args "anomaly_detection" with
    | "forecasting" -> Forecasting
    | "classification" -> Classification
    | "embedding" -> Embedding
    | "regression" -> Regression
    | _ -> AnomalyDetection
  in
  let profile =
    Dagents_dataset_compiler.build_profile
      ~scope_id:(arg_value "--scope-id" args "scope")
      ~scope_kind:Source
      ~extraction_strategy:Tabular
      [ [ ("value", VFloat 1.0); ("score", VFloat 0.2) ] ]
  in
  let plan = Dagents_model_router.route profile task in
  if arg_value "--output" args "text" = "json" then
    output_json (Json_codec.route_plan_to_yojson plan)
  else print_endline (string_of_model_family plan.selected_model)

(** Handle [dagentsc dataset profile] using a small built-in tabular dataset. *)
let dataset_profile args =
  let scope_id = arg_value "--scope-id" args "scope" in
  let profile =
    Dagents_dataset_compiler.build_profile
      ~scope_id
      ~scope_kind:Source
      ~extraction_strategy:Tabular
      [
        [ ("value", VFloat 1.0); ("score", VFloat 0.2) ];
        [ ("value", VFloat 2.0); ("score", VFloat 0.4) ];
      ]
  in
  if arg_value "--output" args "text" = "json" then
    output_json (Json_codec.dataset_profile_to_yojson profile)
  else (
    print_endline ("records=" ^ string_of_int profile.record_count);
    print_endline ("partitions=" ^ string_of_int profile.partition_count) )

(** Read JSON from a named file/stdin flag, such as [--records] or [--rules]. *)
let read_json_from_flag flag args =
  let input = arg_value flag args "-" in
  if input = "-" then Yojson.Safe.from_string (read_all stdin) else Yojson.Safe.from_file input

(** Handle source validation, metadata, and extraction-plan compilation. *)
let dataset_source action args =
  let source = Json_codec.source_spec_of_yojson (read_json_input args) in
  match action with
  | "validate" ->
      output_json
        (Json_codec.yojson_of_source_validation_result
           (Dagents_dataset_compiler.validate_source source))
  | "metadata" ->
      output_json
        (Json_codec.yojson_of_source_metadata
           (Dagents_dataset_compiler.metadata_of_source source))
  | "extract" ->
      output_json
        (Json_codec.yojson_of_extraction_plan
           (Dagents_dataset_compiler.compile_extraction_plan source))
  | _ -> usage ()

(** Handle schema-contract validation over record JSON. *)
let dataset_schema action args =
  match action with
  | "validate" ->
      let records = Json_codec.records_of_yojson (read_json_from_flag "--records" args) in
      let contract = Json_codec.schema_contract_of_yojson (read_json_from_flag "--contract" args) in
      let report =
        Dagents_dataset_compiler.validate_schema_contract contract
          (Dagents_dataset_compiler.infer_schema records)
      in
      output_json (Json_codec.yojson_of_schema_validation_report report)
  | _ -> usage ()

(** Handle data-quality evaluation over record JSON. *)
let dataset_quality action args =
  match action with
  | "evaluate" ->
      let records = Json_codec.records_of_yojson (read_json_from_flag "--records" args) in
      let rules =
        match read_json_from_flag "--rules" args with
        | `List values -> List.map Json_codec.quality_rule_of_yojson values
        | value -> [ Json_codec.quality_rule_of_yojson value ]
      in
      let report = Dagents_dataset_compiler.evaluate_quality_report records rules in
      output_json (Json_codec.yojson_of_quality_report report)
  | _ -> usage ()

(** Handle transform-plan compilation and transform execution. *)
let dataset_transform action args =
  let records = Json_codec.records_of_yojson (read_json_from_flag "--records" args) in
  let operations = Json_codec.transform_operations_of_yojson (read_json_from_flag "--operations" args) in
  let plan =
    Dagents_dataset_compiler.compile_transform_plan
      ~plan_id:(arg_value "--plan-id" args "transform-plan")
      operations records
  in
  match action with
  | "compile" -> output_json (Json_codec.yojson_of_transform_plan plan)
  | "apply" ->
      output_json
        (Json_codec.yojson_of_records
           (Dagents_dataset_compiler.apply_transform_plan plan records))
  | _ -> usage ()


(** Handle [dagentsc governance ...].

    The governance commands expose the Ethical-Restriction Rails so a service
    can ask what protection a request needs without embedding the policy in its
    own code. [restrict] plans the protection, [assess] scores a requester, and
    [policy] says whether a classification may be used or registered. All three
    are read-only: they decide, they never enforce, and enforcement stays with
    the Ethical Guard inside the LMA and GMA. *)
let governance action args =
  match action with
  | "restrict" ->
      let request = Json_codec.restriction_request_of_yojson (read_json_input args) in
      output_json (Json_codec.yojson_of_restriction_plan (Dagents_governance_compiler.plan_restrictions request))
  | "assess" ->
      let requester = Json_codec.requester_of_yojson (read_json_input args) in
      output_json (Json_codec.yojson_of_kyu_assessment (Dagents_governance_compiler.assess_requester requester))
  | "policy" ->
      let use = Json_codec.policy_use_of_yojson (read_json_input args) in
      output_json (Json_codec.yojson_of_policy_answer (Dagents_governance_compiler.decide_policy_use use))
  | _ -> usage ()

(** Read the round manifest from the [manifest] key of an input payload. *)
let manifest_from_payload fields = Json_codec.round_manifest_of_yojson (assoc_field "manifest" fields)

(** Handle [dagentsc federation round ...]. *)
let federation_round action args =
  let fields = object_fields (read_json_input args) in
  let manifest = manifest_from_payload fields in
  match action with
  | "plan" ->
      let registrations =
        match List.assoc_opt "registrations" fields with
        | Some (`List values) -> List.map Json_codec.site_registration_of_yojson values
        | Some `Null | None -> []
        | _ -> invalid_arg "Expected registrations list"
      in
      output_json
        (Json_codec.yojson_of_round_plan (Dagents_federation_compiler.compile_round_plan manifest registrations))
  | "digest" ->
      output_json
        (`Assoc
           [
             ("roundId", `String manifest.round_id);
             ("roundDigest", `String (Dagents_federation_compiler.round_digest manifest));
           ])
  | _ -> usage ()

(** Handle [dagentsc federation round recover].

    Reads what recovery knows about one round stored before a restart:
    [{"status", "phase", "readable", "updatesKept", "candidateRegistered",
    "oldestUpdateAgeSeconds", "updateMaxAgeSeconds"}]. Prints whether to keep
    or close the round, the reason for a close and a sentence. A close is a
    normal result, so it exits 0. Input with a missing key, an unknown status
    or phase, a value of the wrong type, an age that is negative or not finite,
    or a limit that is not a finite number above 0 is refused. *)
let federation_round_recover args =
  let request = Json_codec.round_recovery_request_of_yojson (read_json_input args) in
  output_json (Json_codec.yojson_of_round_recovery (Dagents_federation_compiler.decide_round_recovery request))

(** Handle [dagentsc federation round step].

    Reads [{"roundId", "round", "step"}] and prints whether the round takes the
    step, the refusal and its reason. A refusal is a normal result, so it exits
    0. [round] is [null] when the id is not stored, and then only a [dispatch]
    step can be decided. *)
let federation_round_step args =
  let round_id, round, step = Json_codec.round_step_request_of_yojson (read_json_input args) in
  output_json (Json_codec.yojson_of_step_answer (Dagents_federation_compiler.decide_round_step ~round_id round step))

(** Handle [dagentsc federation job check].

    Reads [{"step", "job", "model", "site"}]: a round's job and what the site
    knows about it. Prints whether the site takes the job, the refusal and its
    reason, whether the job's digest is the manifest's, and the fields the job
    may touch. A refusal is a normal result, so it exits 0. *)
let federation_job action args =
  match action with
  | "check" ->
      let request = Json_codec.job_request_of_yojson (read_json_input args) in
      output_json (Json_codec.yojson_of_job_answer (Dagents_federation_compiler.check_job request))
  | _ -> usage ()

(** Handle [dagentsc federation aggregate readiness].

    [selectedSites] is optional: without it the selection is not checked, so
    inputs written before the key existed give the same answer. *)
let federation_aggregate action args =
  match action with
  | "readiness" ->
      let fields = object_fields (read_json_input args) in
      let manifest = manifest_from_payload fields in
      let results =
        match List.assoc_opt "results" fields with
        | Some (`List values) -> List.map Json_codec.site_result_of_yojson values
        | Some `Null | None -> []
        | _ -> invalid_arg "Expected results list"
      in
      let selection = Json_codec.selection_of_yojson (List.assoc_opt "selectedSites" fields) in
      output_json
        (Json_codec.yojson_of_aggregation_readiness
           (Dagents_federation_compiler.evaluate_aggregation_readiness ~selection manifest results))
  | _ -> usage ()

(** Handle [dagentsc federation release evaluate]. *)
let federation_release action args =
  match action with
  | "evaluate" ->
      let fields = object_fields (read_json_input args) in
      let gates =
        match List.assoc_opt "gates" fields with
        | Some (`List values) -> List.map Json_codec.release_gate_of_yojson values
        | Some `Null | None -> []
        | _ -> invalid_arg "Expected gates list"
      in
      let metric_bundle name =
        match List.assoc_opt name fields with
        | Some (`Assoc values) ->
            List.map
              (function
                | key, `Float value -> (key, value)
                | key, `Int value -> (key, float_of_int value)
                | key, _ -> invalid_arg ("Expected numeric metric " ^ name ^ "." ^ key))
              values
        | Some `Null | None -> []
        | _ -> invalid_arg ("Expected numeric object field: " ^ name)
      in
      let string_or name fallback =
        match List.assoc_opt name fields with Some (`String value) -> value | _ -> fallback
      in
      let optional_string name =
        match List.assoc_opt name fields with Some (`String v) -> Some v | _ -> None
      in
      output_json
        (Json_codec.yojson_of_release_decision
           (Dagents_federation_compiler.evaluate_release gates (metric_bundle "candidateMetrics")
              (metric_bundle "baselineMetrics")
              (string_or "candidateVersion" "candidate")
              (optional_string "rollbackVersion")
              (string_or "roundId" "unknown-round")))
  | _ -> usage ()

(** Handle [dagentsc federation model lifecycle].

    Reads [{"version": ..., "event": {"kind": ...}}] and prints whether the
    event is allowed, the refusal and its reason, and the status changes a
    model registry applies. A refusal is a normal result, so it exits 0. A
    [release_evaluated] event may carry [storedDecision], the decision the
    version already holds; then the same decision for the same round changes
    nothing, and a different one is refused as [decision_differs]. *)
let federation_model action args =
  match action with
  | "lifecycle" ->
      let request = Json_codec.lifecycle_request_of_yojson (read_json_input args) in
      output_json (Json_codec.yojson_of_lifecycle_outcome (Dagents_federation_compiler.decide_model_lifecycle request))
  | _ -> usage ()

(** Dispatch the top-level command.

    The nested pattern match keeps command names explicit and makes unsupported
    command shapes fall back to [usage]. *)
let () =
  let args = Array.to_list Sys.argv |> List.tl in
  match args with
  | "manifest" :: "compile" :: rest -> manifest_compile rest
  | "pipeline" :: "compile" :: rest -> pipeline_compile rest
  | "model" :: "route" :: rest -> model_route rest
  | "dataset" :: "profile" :: rest -> dataset_profile rest
  | "dataset" :: "source" :: action :: rest -> dataset_source action rest
  | "dataset" :: "schema" :: action :: rest -> dataset_schema action rest
  | "dataset" :: "quality" :: action :: rest -> dataset_quality action rest
  | "dataset" :: "transform" :: action :: rest -> dataset_transform action rest
  | "governance" :: action :: rest -> governance action rest
  | "federation" :: "round" :: "recover" :: rest -> federation_round_recover rest
  | "federation" :: "round" :: "step" :: rest -> federation_round_step rest
  | "federation" :: "round" :: action :: rest -> federation_round action rest
  | "federation" :: "job" :: action :: rest -> federation_job action rest
  | "federation" :: "aggregate" :: action :: rest -> federation_aggregate action rest
  | "federation" :: "release" :: action :: rest -> federation_release action rest
  | "federation" :: "model" :: action :: rest -> federation_model action rest
  | _ -> usage ()
