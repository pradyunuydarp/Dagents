// The survey's content for the deck, condensed from section 5 of the paper and its survey notes
// (docs/reports/dagents_survey_paper/sections/). Change the paper first.

const list = [
  {
    short: "Responsible AI",
    name: "Responsible-AI practice",
    examples: "principles, Privacy by Design, model cards, audits, fairness toolkits, guardrails",
    finding: "Responsible-AI practice decides through people, at fixed points",
    points: [
      "Five principles recur across 84 guideline documents; how to apply them is not agreed {{jobin2019global}}",
      "Design methods, documentation and audits act before or after a system runs, not per request {{cavoukian2010privacy,mitchell2019model,raji2020closing}}",
      "Fairness toolkits compute metrics in development; a data scientist decides what to apply {{bellamy2019ai,weerts2023fairlearn}}",
      "Per-request enforcement appears only in runtime guardrails: LLM input and output, agent tool calls, and GRAILS for structured data {{rebedea2023nemo,debenedetti2026defeating,kulkarni2025grails}}",
      "Guardrails AI's default on a failed check is noop: the output passes and the failure is logged {{guardrailsai2026onfail}}",
    ],
    closest: "GRAILS's strategy table {{kulkarni2025grails}}. CaMeL {{debenedetti2026defeating}} and AgentSpec {{wang2026agentspec}}: a deterministic allow or deny, with a reason, at a boundary. FactSheets {{arnold2019factsheets}}: evidence that is only added to.",
    stronger: "Eliciting values, measuring and reducing unfairness, documenting models and data, external review, and moderating free text.",
    notes: `Jobin, Ienca and Vayena 2019; Mittelstadt 2019; Morley et al. 2020 and 2023. Guardrails: NeMo Guardrails,
      Llama Guard, ShieldGemma, Granite Guardian, Guardrails AI. Agent enforcement: CaMeL and AgentSpec. We found no
      work that cites GRAILS as of 16 November 2026.`,
  },
  {
    short: "Policy engines",
    name: "Access control and policy engines",
    examples: "RBAC, ABAC, XACML, OPA, Cedar, Zanzibar, warehouse masking policies",
    finding: "Policy engines mostly answer permit or deny, at one store",
    points: [
      "The split between a decision point and an enforcement point dates from IETF RFC 2753 of 2000 {{yavatkar2000framework}}; GRAILS and Dagents are instances of it",
      "XACML {{oasis2013xacml}}, AuthZEN {{openid2026authzen}} and Cedar {{cutler2024cedar}} return permit or deny; how much to return travels beside the answer",
      "Warehouses decide the form of the data (masks, row filters, minimum group size) inside the engine that holds the pooled data {{snowflake2026masking,snowflake2026aggregation,databricks2026filters}}",
      "Cedar proves properties of its language in Lean and analyses policies with SMT {{cutler2024cedar,disselkoen2024how}}",
      "If the decision point is unreachable: Envoy denies by default {{envoy2026extauthz}}, OPA Gatekeeper admits {{gatekeeper2026failing}}, Ranger uses cached policies {{cloudera2026rangerha}}",
    ],
    closest: "The decision and enforcement split, with an enforcement point that denies when in doubt. Purpose binding, as in Hippocratic databases {{agrawal2002hippocratic}} and Meta's Policy Zones {{meta2025policyzones}}.",
    stronger: "Formal analysis (Cedar {{cutler2024cedar}}, Zelkova {{backes2018semantic}}), measuring a rule before enforcing it (Meta's logging mode {{meta2024purpose}}), and logs with proofs of inclusion {{laurie2013certificate}}.",
    notes: `Credit the pattern to this family: Samarati and De Capitani di Vimercati; RFC 2753; XACML; NIST ABAC. Blockaid argues
      against changing results at all, because query modification can return misleading results. No work in this family
      enforces at independent sites under a coordinator that may not read their rows, or governs model release.`,
  },
  {
    short: "Privacy techniques",
    name: "Privacy-enhancing technologies",
    examples: "k-anonymity, disclosure control, differential privacy, PINQ, OpenDP, Tumult",
    finding: "Privacy techniques supply mechanisms; people set the parameters",
    points: [
      "GRAILS's strategies come from statistical disclosure control: suppression, top coding, microaggregation, generalisation {{hundepool2012statistical}}",
      "Linkage, composition and reconstruction attacks defeat these syntactic protections {{narayanan2008robust,ganta2008composition,dinur2003revealing}}",
      "Differential privacy holds against any outside knowledge and composes {{dwork2006calibrating}}; the 2020 US Census adopted it {{abowd2022topdown}}",
      "In every DP system surveyed, a person sets ε and the unit of privacy; software derives the noise and keeps the budget {{mcsherry2009privacy,berghel2022tumult}}",
      "No surveyed system sets the privacy parameter from the requester's trust or purpose",
    ],
    closest: "Cohere's planner never touches the data {{kuchler2024cohere}}. LinkedIn's budget service refuses a query it cannot afford {{rogers2021linkedin}}. Fuzz proves the bound in a type system {{reed2010distance}}.",
    stronger: "Provable bounds, privacy accounting across releases, and unpredictable noise. Dagents's typed table proves only that every input has a decision.",
    notes: `A rule that chooses a transformation is not a privacy bound. Generalisation, masking and exact-count thresholds give
      no bound against outside knowledge. Dagents's noise is seeded from the request id so an auditor can reproduce it, and
      for a model update the coordinator knows that id; the paper lists this as a limitation.`,
  },
  {
    short: "Federated learning",
    name: "Federated learning",
    examples: "FedAvg, secure aggregation, DP-FedAvg, Flower, NVIDIA FLARE, Substra, FLA3",
    finding: "Federated learning keeps data local and leaves release to people",
    points: [
      "Gradients can be inverted and membership inferred, so keeping raw data local is not enough {{zhu2019deep,shokri2017membership}}",
      "Defences (secure aggregation {{bonawitz2017practical}}, differential privacy {{mcmahan2018learning}}, robust aggregation {{blanchard2017machine}}) are chosen in code",
      "Governance lives in provisioning, site policy files, people, ledgers, or a policy language {{nvidia2026flareprivacy,galtier2019substra,zhang2026building}}",
      "Model release is the stage covered least; release rules are organisational",
      "Scale exists: the FeTS study used data from 71 sites on six continents {{pati2022federated}}",
    ],
    closest: "FLA3 {{zhang2026building}} checks XACML policies when a node joins and in every round, fails closed and signs its records. Gating participation outside the learning code is not new.",
    stronger: "Cryptographic secure aggregation, calibrated privacy accounting, robust aggregation, attestation, and studies across dozens of sites.",
    notes: `NVIDIA FLARE's privacy.json forces filters on every job at a site; authorization.json controls who may submit jobs.
      Substra is the one framework where release follows from coded rules: a model inherits the intersection of its inputs'
      permissions. Google: all future Gboard language model launches will require DP guarantees.`,
  },
  {
    short: "Code to data",
    name: "Code to data: analytics and research environments",
    examples: "DataSHIELD, OHDSI, OpenSAFELY, GRAIMatter, clean rooms, SMCQL, Conclave",
    finding: "Code-to-data systems control what leaves, in five different ways",
    points: [
      "A function library with thresholds the custodian sets (DataSHIELD {{gaye2014datashield}}, SHRINE {{weber2009shared}})",
      "Site staff review the code and results (Sentinel {{platt2018fda}}, OHDSI {{ohdsi2026network}}, vantage6 {{moncadatorres2021vantage6}}), or trained checkers review outputs (OpenSAFELY {{opensafely2026release}})",
      "Per-table rules in a vendor's engine (AWS Clean Rooms {{aws2026analysisrules}}; Ads Data Hub's 50-user threshold {{google2026adh}})",
      "A compiler or cryptography (SMCQL {{bater2017smcql}}, Conclave {{volgushev2019conclave}}, Senate {{poddar2021senate}})",
      "Model release came later and separately (GRAIMatter {{jefferson2022graimatter}}); combining permitted means and covariances can rebuild records {{huth2023accessibility}}",
    ],
    closest: "DataSHIELD enforces at the site and filters model fitting too. SMCQL and Conclave derive typed, deterministic plans. GRAIMatter's controls on model release.",
    stronger: "Output checking by people, attack tests before a model leaves, budgets across queries, MPC and trusted hardware, and legal permits.",
    notes: `OpenSAFELY: two trained checkers review every output, and counts of 7 or fewer are redacted. The rule about what
      leaves is often spread across server options, function code, checker guidance and vendor defaults. Huth et al. 2023
      rebuilt protected records from statistics established frameworks permit; any per-request design is exposed to this.`,
  },
  {
    short: "Architecture",
    name: "Architectural precedents",
    examples: "mobile agents, federated databases, data mesh, query planning, Terraform, LLM agents",
    finding: "The architectural ideas are old; Dagents combines them",
    points: [
      "Moving code to data: mobile agents, MapReduce, edge computing, federated databases {{chess1997mobile,dean2008mapreduce,shi2016edge,sheth1990federated}}",
      "Data mesh's federated computational governance is the closest industry statement {{dehghani2020principles}}; a 2024 review calls automating it largely unexplored {{goedegebuure2024datamesh}}",
      "Plan before acting: System R, Terraform, Kubernetes, Nix {{selinger1979access,hashicorp_terraform_plan,kubernetes_controllers,dolstra2004nix}}. A query plan keeps the answer; a restriction plan changes it on purpose",
      "Functional core, imperative shell; make illegal states unrepresentable {{bernhardt2012boundaries,minsky2011ocaml}}",
      "LLM-agent defences such as CaMeL also keep a trusted planner away from untrusted data {{debenedetti2026defeating}}",
    ],
    closest: "Wider et al. {{wider2023decentralized}} run OPA in a sidecar beside each data product, with global sensitivity levels and a deny-all default.",
    stronger: "Formal semantics (NetKAT {{anderson2014netkat}}, Cedar {{cutler2024cedar}}), reproducible builds (Nix {{dolstra2004nix}}), continuous reconciliation (Kubernetes {{kubernetes_controllers}}), graded enforcement with recorded overrides (Sentinel {{hashicorp_sentinel_levels}}).",
    notes: `These are combinations of known primitives, not new primitives. Dagents's agents are services, not language models.
      The compile-time guarantee holds where a non-exhaustive match stops the build: dune's development profile, which CI
      runs on every change, treats the warning as an error.`,
  },
  {
    short: "Release and regulation",
    name: "Release governance and regulation",
    examples: "TFX, model registries, SR 11-7, FDA PCCP, GDPR, HIPAA, EU AI Act, EHDS",
    finding: "Regulation asks for per-request checks and evidence",
    points: [
      "Registries store a model's state; a pipeline step or a person decides each transition {{mlflow2026registry,aws2026sagemakerapproval}}",
      "Device regulators approve an envelope of allowed changes in advance (FDA PCCP {{fda2024pccp}}; AI Act Article 43(4) {{eu2024aiact}})",
      "A program can check: an approved purpose, protocol fields only, thresholds met, a missing metric blocks, logs with the logic's version",
      "A program cannot check that a purpose is real, that thresholds are right, or that oversight works {{green2022flaws}}",
      "No regulation says how a per-request decision is computed, or how to show the reviewed code decided",
    ],
    closest: "AEGIS {{afdideh2026aegis}} turns change control plans into four fixed outcomes. HIPAA's standard protocols {{hhs2026minimum}} are field sets decided in advance.",
    stronger: "Monitoring after release, staged deployment, control of drift across releases, and separation of duties.",
    notes: `Feng et al. 2021 show that repeated approval of small changes can let accuracy drift down. A 2026 study of twelve AI
      Act compliance checkers found they may foster a false sense of compliance. Dagents records whose token approved a
      release, but does not check that the approver is not the person who asked; the paper lists this as a limitation.`,
  },
];

// Rows: family, read, train or compute, send a result, release a model, evidence.
const matrix = [
  ["Responsible AI", "LLM text only {{rebedea2023nemo}}", "design time, by hand", "—", "by hand", "documents"],
  ["Policy engines", "decides, central {{snowflake2026masking}}", "IFC runtimes {{yang2012language}}", "IFC egress", "—", "decision logs"],
  ["Privacy techniques", "mechanism, central {{mcsherry2009privacy}}", "DP training {{mcmahan2018learning}}", "local DP {{erlingsson2014rappor}}", "budget {{luo2021privacy}}", "budget ledger"],
  ["Federated learning", "site filters {{nvidia2026flareprivacy}}", "in the protocol", "site filters", "by hand", "audit files"],
  ["Code to data", "function library {{gaye2014datashield}}", "site review {{ohdsi2026network}}", "by hand {{opensafely2026release}}", "separate, later {{jefferson2022graimatter}}", "logs"],
  ["Architecture", "mediators {{wiederhold1992mediators}}", "—", "—", "deploys, not models", "plans"],
  ["Release and regulation", "principles {{eu2016gdpr}}", "—", "—", "gates, by hand {{baylor2017tfx}}", "logs required"],
  ["GRAILS {{kulkarni2025grails}}", "decides, one vault", "—", "—", "—", "plan, score"],
  ["Dagents", "decides, each site", "before_train", "before_send", "gates, Guard, person", "chain, planner hash"],
];

const gaps = [
  ["1", "The form of the data, decided outside the store", "Where a system decides how much to return and in what form, it usually does so inside the engine that already holds the pooled data."],
  ["2", "Enforcement at independent sources", "Few systems apply one decision model at each source under a coordinator that may not read the source's rows."],
  ["3", "One rule set across the lifecycle", "Reading, training, sending and releasing use different mechanisms and people; release is covered least."],
  ["4", "Decisions that can be read, tested and replayed", "The rule about what leaves is often spread across options, code, guidance and defaults."],
  ["5", "Failure behaviour and evidence", "Defaults when the decision point fails differ, and logs rarely name the logic that decided."],
];

// The systems nearest to Dagents: name, what it does, what it leaves out.
const nearest = [
  ["FLA3 {{zhang2026building}}", "checks a written policy when a node joins and in every round; fails closed; signs its log", "what each field may show; model release"],
  ["DataSHIELD {{gaye2014datashield,datashield2026disclosure}}", "runs only safe functions at each site, with minimum group sizes, for model fitting too", "who is asking; a separate release decision"],
  ["SMCQL {{bater2017smcql}} and Conclave {{volgushev2019conclave}}", "plan which steps of a query must run under secure computation", "training and release"],
  ["Confidential federated computations {{eichner2024confidential}}", "one policy for learning and analytics, enforced by trusted hardware", "model release gates; ordinary servers"],
  ["Cedar {{cutler2024cedar}}", "access decisions with proofs and change analysis", "how much of the data to return"],
  ["Data mesh with OPA {{wider2023decentralized}}", "a policy engine beside each data product; denies by default", "model updates and release"],
];

const compare = [
  ["Responsible AI", "GRAILS's table {{kulkarni2025grails}}; allow or deny with a reason {{wang2026agentspec}}", "enforces per request on typed data at each source", "fairness, documentation, external review"],
  ["Policy engines", "decision and enforcement split {{yavatkar2000framework}}; deny when in doubt {{oasis2013xacml}}", "decides a per-field form outside the store", "formal analysis {{cutler2024cedar}}; provable logs {{crosby2009efficient}}"],
  ["Privacy techniques", "generalise, suppress, minimum counts {{hundepool2012statistical}}, clip, noise {{dwork2006calibrating}}", "chooses from trust, purpose and granularity", "provable bounds {{dwork2014algorithmic}}; accounting {{rogers2021linkedin}}; unpredictable noise"],
  ["Federated learning", "rounds, quorum, clipping {{bonawitz2019towards,mcmahan2018learning}}; delegates the protocol", "one planner for fields, participation, release", "secure aggregation {{bonawitz2017practical}}; attestation {{eichner2024confidential}}; scale"],
  ["Code to data", "site enforcement {{gaye2014datashield}}; typed plans {{bater2017smcql}}; minimum counts", "one rule set for reads, updates and release", "output checkers {{opensafely2026release}}; attack tests {{jefferson2022graimatter}}; MPC; permits"],
  ["Architecture", "code to data {{dean2008mapreduce}}; plan first {{selinger1979access}}; functional core {{bernhardt2012boundaries}}", "applies them to disclosure across organisations", "formal semantics {{anderson2014netkat}}; reproducible builds {{dolstra2004nix}}"],
  ["Release and regulation", "gates on fixed thresholds {{baylor2017tfx}}; missing metric blocks", "planner decides every status change", "monitoring; staged roll-out {{aws2026sagemakershadow}}; separation of duties {{fed2011sr117}}"],
];

module.exports = {
  total: 294,
  list,
  matrix,
  matrixNotes: `Each cell names the usual practice in the field, not every system in it. GRAILS covers one stage, at one
    store. Dagents covers all four stages with one decision model, at each site.`,
  gaps,
  gapNotes: `None of these gaps means that no system does the thing; the survey names systems that do part of each. The gaps
    are in the combination. GRAILS addresses the first for one application with one store.`,
  nearest,
  compare,
  compareNotes: `Where a team already has mature parts (Cedar or OPA, FLARE's site filters, a DP library, a model registry), it
    could assemble most of this. What it would still write is the glue the gaps describe. Dagents is an alpha with one
    worked study, so assembling mature parts may be the better choice for some teams.`,
};
