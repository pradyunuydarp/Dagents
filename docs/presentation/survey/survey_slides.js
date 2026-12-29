// The results, related work, discussion and backup slides.
// The related-work findings mirror section 5 of the paper; keep the two in step.

const FAMILIES = require("./families.js");

async function rules(k) {
  const { content, table, text, notes, caption, M, W, HEX } = k;
  const s = content("The question", "The rules", "The rules behind the answers apply per request or per release");
  caption(s, "Table", "Legal requirements that a governance layer has to turn into checks.");
  table(s, ["Requirement", "Where it is written", "When it is checked"], [
    ["Purpose limitation and data minimisation", "GDPR, Article 5(1)(b) and (c) {{eu2016gdpr}}", "each use of personal data"],
    ["Minimum necessary use and disclosure", "HIPAA Privacy Rule, 45 CFR 164.502(b) and 164.514(d) {{ecfr2026part164}}", "each use or disclosure"],
    ["Data protection by design and by default", "GDPR, Article 25 {{eu2016gdpr}}", "design, and each processing default"],
    ["Automatic logs of a high-risk AI system", "EU AI Act, Article 12 {{eu2024aiact}}", "over the system's lifetime"],
    ["Human oversight of a high-risk AI system", "EU AI Act, Article 14 {{eu2024aiact}}", "each use the system supports"],
    ["Planned, controlled changes to a learning device", "FDA guidance on Predetermined Change Control Plans, December 2024 {{fda2024pccp}}", "each model change"],
  ], M, 1.95, W - 2 * M, [4.1, 5.0, W - 2 * M - 9.1], { fontSize: 13, rowH: 0.55 });
  text(s, "Design-time methods and audits help, but a rule checked per request needs a decision made per request, and a record of it.", M, 5.95, W - 2 * M, 0.6, { fontSize: 14, color: HEX.grey });
  notes(s, `Exact provisions are in the paper's references. These are the requirements a governance layer has to turn
    into checks. Most of them apply each time data is used or a model changes, not once at design time.`);
}

async function caseStudy(k) {
  const { pres, content, card, text, bullets, notes, table, caption, pill, M, W, HEX, C } = k;
  {
    const s = content("Case study and demo", "Release", "The release gates stopped a model with too small a gain");
    caption(s, "Table", "The five release gates and the candidate's results {{dagents2026repo}}.");
    const gates = [
      ["discrimination", "AUC 0.786", "at least 0.7", "pass"],
      ["improves on the model in use", "AUC 0.786", "at least 0.777 + 0.02", "fail"],
      ["subgroup fairness", "AUC gap 0.022", "at most 0.1", "pass"],
      ["sensitivity at the alert threshold", "0.922", "at least 0.8", "pass"],
      ["alert burden", "853 per 1,000", "at most 750", "fail"],
    ];
    const body = gates.map((g) => [g[0], g[1], g[2], { text: g[3], options: { bold: true, color: HEX.white, fill: { color: g[3] === "pass" ? HEX.permit : HEX.deny }, align: "center" } }]);
    table(s, ["Gate", "Candidate", "Required", "Result"], body, M, 1.95, 8.2, [3.4, 1.7, 2.0, 1.1], { fontSize: 13, rowH: 0.5 });
    card(s, 9.2, 1.95, 3.53, 3.1);
    text(s, "Decision", 9.42, 2.1, 3.1, 0.4, { fontSize: 15, bold: true });
    pill(s, "reject", "deny", 9.42, 2.6, 1.3, 0.4);
    text(s, "The hospitals keep the model in use. The candidate gains 0.009 AUC, less than the 0.02 the consortium asked for.", 9.42, 3.15, 3.1, 1.8, { fontSize: 13 });
    text(s, "The candidate is tested on the hospitals that trained it, which flatters its AUC by about 0.02, so a gain of 0.009 may be no gain at all. The run has no randomness and repeats exactly on the published data.", M, 5.35, W - 2 * M, 0.9, { fontSize: 14, color: HEX.grey });
    notes(s, `Five gates; one blocking failure is enough to reject. A gate whose metric is missing would also block.
      The comments next to each gate in the demo's conditions.py give the reason for its threshold.`);
  }
  {
    const s = content("Case study and demo", "Cost", "In this study the Guard cost 0.0005 AUC");
    caption(s, "Figure", "AUC of one candidate on each hospital's exact and guarded records {{dagents2026repo}}. The axis starts at 0.70.");
    s.addChart(pres.charts.BAR, [
      { name: "Scored on exact records", labels: ["United Kingdom (524)", "Italy (292)", "Switzerland (198)"], values: [0.7594, 0.8117, 0.8185] },
      { name: "Scored on guarded records", labels: ["United Kingdom (524)", "Italy (292)", "Switzerland (198)"], values: [0.7593, 0.8115, 0.8184] },
    ], {
      x: M, y: 1.9, w: 7.6, h: 4.6, barDir: "col", barGapWidthPct: 60,
      chartColors: [HEX.ink, "8C959F"], showLegend: true, legendPos: "b", legendFontSize: 12, legendFontFace: "+mn-lt",
      showValue: true, dataLabelPosition: "outEnd", dataLabelFormatCode: "0.0000", dataLabelFontSize: 11, dataLabelFontFace: "+mn-lt", dataLabelColor: HEX.ink,
      valAxisMinVal: 0.7, valAxisMaxVal: 0.85, valAxisLabelFormatCode: "0.00", valAxisLabelFontSize: 11, catAxisLabelFontSize: 12,
      valAxisLabelFontFace: "+mn-lt", catAxisLabelFontFace: "+mn-lt", catAxisLabelColor: HEX.grey, valAxisLabelColor: HEX.grey,
      valGridLine: { color: "D5D9DD", size: 0.5 }, catGridLine: { style: "none" },
      showTitle: false,
    });
    card(s, 8.6, 1.95, 4.13, 2.3);
    text(s, "0.7864 → 0.7859", 8.82, 2.1, 3.7, 0.8, { fontSize: 28, fontFace: "Cambria", bold: true, valign: "middle" });
    text(s, "size-weighted AUC of a candidate trained on exact values → trained on guarded values", 8.82, 2.95, 3.7, 0.8, { fontSize: 13, color: HEX.grey });
    text(s, "The Guard generalises hours since onset and systolic blood pressure to the nearest 10 when a site reads its records, so the round's code never sees exact values. To change the cost, a consortium changes the classification, not the code.", 8.6, 4.5, 4.13, 2.0, { fontSize: 13 });
    notes(s, `Two measurements. Training: we ran the pilot twice, once as committed and once with the two fields lowered to
      medium sensitivity so the Guard returns them unchanged; the candidates reach 0.7864 and 0.7859. Scoring: the
      chart shows the guarded candidate scored on each hospital's exact and guarded records. This answers the
      utility question for one study only: one model, one dataset, run by us. The value axis starts at 0.70 so the bars
      can be read; the differences are in the fourth decimal place.`);
  }
  {
    const s = content("Case study and demo", "Demo", "Demo: what to show");
    const steps = [
      ["Build the planner and start the demo", "cd bindings/ocaml && opam exec -- dune build ./bin/dagentsc.exe\napps/healthcare-demo/scripts/run_frontend_demo.sh"],
      ["Ask the Guard", "Choose a hospital, change Requester verified, the granularity and the Cohort size, then select Ask the guard. Each answer names the LMA route that decided."],
      ["Run the pilot", "Select Run the pilot: eight rounds, then the release gates and the decision."],
      ["Open a hospital view", "See that hospital's records, its charts and the counts it reports."],
      ["Read the API calls", "Each panel's Dagents API calls table names the agent and route behind the answer."],
    ];
    steps.forEach(([h, b], i) => {
      const y = 1.95 + i * 0.95;
      text(s, String(i + 1), M, y, 0.5, 0.6, { fontSize: 24, fontFace: "Cambria", bold: true });
      text(s, h, M + 0.6, y, 3.6, 0.8, { fontSize: 15, bold: true });
      text(s, b, M + 4.3, y, W - 2 * M - 4.3, 0.85, { fontSize: i === 0 ? 12 : 13, fontFace: i === 0 ? "Courier New" : "Calibri" });
    });
    text(s, "Published demo: pradyunuydarp.github.io/Dagents/healthcare-demo/ (the first request after an idle period takes about 20 seconds)", M, 6.55, W - 2 * M, 0.35, { fontSize: 12, color: HEX.grey, hyperlink: { url: "https://pradyunuydarp.github.io/Dagents/healthcare-demo/" } });
    notes(s, `A local run needs OCaml with opam, Node.js 22 and a Python virtual environment; step 5 of the learning guide
      covers the setup. Without the planner the Guard denies every request, which is correct but makes every
      panel a denial, so the script checks for it first.`);
  }
}

async function related(k) {
  const { pres, content, card, text, bullets, notes, table, caption, M, W, HEX } = k;
  pres.addSection({ title: "Related work" });
  {
    const s = pres.addSlide({ masterName: "SECTION_DARK", sectionTitle: "Related work" });
    s.addText("Part 3", { placeholder: "kicker" });
    s.addText("How much of this already exists?", { placeholder: "title" });
    s.addText(`We read ${FAMILIES.total} papers, products, standards and laws. Most of the parts exist. We did not find them together.`, { placeholder: "body" });
    notes(s, `This was a structured narrative review, not a systematic one. Academic references were checked against Crossref
      or arXiv, and products are described from their own pages as of November 2026. One slide per field is in the backup.`);
  }
  {
    const s = content("Related work", "Overview", "Where each field decides and enforces");
    caption(s, "Table", "The usual practice in each field, at each stage of a study.");
    const stages = ["Read", "Compute or train", "Send a result", "Release a model", "Leaves evidence"];
    const rows = FAMILIES.matrix.map((r) => [
      { text: r[0], options: { bold: /^(Dagents|GRAILS)/.test(r[0]) } },
      ...r.slice(1).map((c) => ({ text: c, options: { align: "center", fontSize: 12, color: c === "—" ? HEX.grey : HEX.ink } })),
    ]);
    table(s, ["Field", ...stages], rows, M, 1.9, W - 2 * M, [3.4, ...stages.map(() => (W - 2 * M - 3.4) / stages.length)], { fontSize: 12, rowH: 0.42 });
    text(s, "by hand: a person decides · central: in one engine that holds the data · —: the field does not usually cover the stage", M, 6.35, W - 2 * M, 0.4, { fontSize: 12, color: HEX.grey });
    notes(s, FAMILIES.matrixNotes);
  }
  {
    const s = content("Related work", "Closest work", "Six systems that already do part of this");
    caption(s, "Table", "The systems nearest to Dagents.");
    table(s, ["System", "What it already does", "What it leaves out"], FAMILIES.nearest, M, 1.95, W - 2 * M, [3.0, 4.9, W - 2 * M - 7.9], { fontSize: 13, rowH: 0.62 });
    notes(s, `If you only need to control who takes part in federated training, look at FLA3 first. If you need yes-or-no access
      decisions with proofs, use Cedar. We borrowed ideas from most of the systems on this slide.`);
  }
  {
    const s = content("Related work", "What is missing", "What we did not find in one system");
    FAMILIES.gaps.forEach(([id, h, b], i) => {
      const y = 1.95 + i * 0.95;
      card(s, M, y, W - 2 * M, 0.82);
      text(s, id, M + 0.2, y + 0.18, 0.7, 0.45, { fontSize: 18, bold: true, fontFace: "Cambria" });
      text(s, h, M + 0.95, y + 0.1, 3.6, 0.62, { fontSize: 15, bold: true, valign: "middle" });
      text(s, b, M + 4.7, y + 0.1, W - 2 * M - 4.9, 0.62, { fontSize: 13, valign: "middle" });
    });
    notes(s, FAMILIES.gapNotes);
  }
}

async function discussion(k) {
  const { pres, content, card, text, bullets, notes, table, caption, M, W, HEX } = k;
  pres.addSection({ title: "Discussion" });
  {
    const s = content("Discussion", "GRAILS", "Dagents next to GRAILS");
    caption(s, "Table", "GRAILS and Dagents compared.");
    table(s, ["", "GRAILS {{kulkarni2025grails}}", "Dagents {{dagents2026repo}}"], [
      ["Inputs", "sensitivity × trust × granularity", "the same, plus approved purpose and minimum cohort as request-level checks"],
      ["Granularities", "cell, row, column, table", "the same, plus model update"],
      ["Strategies", "one or more SDC techniques per case", "exactly one of seven strategies per case"],
      ["Trust", "fuzzy inference over user attributes", "0.7 × verified share + 0.3 × compliance history"],
      ["Protection profile", "language model fine-tuned on regulations", "a classification the application declares"],
      ["Where data is", "one Privacy Vault", "each source's own store"],
      ["Boundaries", "the response to a request", "before_train, before_read, before_send, before_release"],
      ["Planner", "Java, in process, design patterns", "OCaml, separate process, total match"],
      ["Planner fails", "not stated", "deny, and record the denial"],
      ["Evidence", "Filtering Score; plan stored in a rule base", "filtering score; hash-chained record naming the planner"],
      ["Evaluation", "open government data, Filtering Score", "1,014 trial records, AUC cost and release gates"],
    ], M, 1.85, W - 2 * M, [2.4, 4.4, W - 2 * M - 6.8], { fontSize: 11, rowH: 0.37 });
    notes(s, `Dagents keeps the GRAILS split and its three inputs. It replaces the learned parts with declared data and a
      fixed formula so that a plan can be computed again from its request, and it moves the Guard to each source
      and to every boundary.`);
  }
  {
    const s = content("Discussion", "Debts", "What we borrowed, and where the source is better");
    caption(s, "Table", "What Dagents takes from each field, how it differs, and where the field is stronger.");
    table(s, ["Field", "Dagents takes", "Dagents differs", "The field is stronger at"], FAMILIES.compare, M, 1.85, W - 2 * M, [2.6, 3.3, 3.3, W - 2 * M - 9.2], { fontSize: 11, rowH: 0.6 });
    notes(s, FAMILIES.compareNotes);
  }
  {
    const s = content("Discussion", "Limits", "What this work does not show");
    card(s, M, 1.95, 6.0, 4.75);
    text(s, "Limits of the design", M + 0.22, 2.1, 5.6, 0.4, { fontSize: 16, bold: true });
    bullets(s, [
      "A strategy is not a privacy proof: clipping and noise are not differential privacy without an accountant and a budget",
      "The table encodes a judgement; typing makes it complete, a consortium must still review it",
      "Noise is seeded from the request id, which the coordinator knows for an update, so it can remove the noise",
      "Nothing checks that the approver is not the person who asked; decisions are made one request at a time, with exact-count thresholds",
      "Trust is computed from attributes the caller supplies",
      "Refusals made before the planner is asked, and a site's outcome-rate check, are not logged",
      "The chain detects tampering; records are not signed",
    ], M + 0.22, 2.6, 5.6, 4.0, { fontSize: 14 });
    card(s, 6.73, 1.95, 6.0, 4.75);
    text(s, "Limits of the evidence", 6.95, 2.1, 5.6, 0.4, { fontSize: 16, bold: true });
    bullets(s, [
      "One study, one model, one dataset, run by the authors; records from 1991 to 1996",
      "Planner timed at about 2 ms a call on one machine, not under load; adoption effort not measured",
      "No independent deployment; the comparison is an analysis of designs",
      "The survey is a narrative review by the authors of one of the systems it compares",
    ], 6.95, 2.6, 5.6, 4.0, { fontSize: 14 });
    notes(s, `These are stated once in the paper's limitations section. Architecture is not compliance: regulations also
      require administrative and physical safeguards and independent audits.`);
  }
  {
    const s = pres.addSlide({ masterName: "SECTION_DARK", sectionTitle: "Discussion" });
    s.addText("Summary", { placeholder: "kicker" });
    s.addText("One planner decides, and a guard at each site carries it out", { placeholder: "title" });
    s.addText([
      { text: "Next: a privacy accountant, a site secret in the noise seed, a second person for approvals, signed records, a test of monotonicity in sensitivity, and a study with an independent team.", options: { breakLine: true } },
      { text: " ", options: { breakLine: true } },
      { text: "Paper: docs/reports/dagents_survey_paper.pdf · Framework site: pradyunuydarp.github.io/Dagents" },
    ], { placeholder: "body" });
    notes(s, `Three things to remember. The decisions sit in one program that can be read and rerun. They take effect wherever
      data or a model changes hands, and silence means no. On three hospitals' records this cost 0.0005 AUC. That is one
      study, and what we need most now is for someone else to run it.`);
  }
}

async function backup(k) {
  const { pres, content, card, text, bullets, notes, table, caption, M, W, HEX } = k;
  pres.addSection({ title: "Backup" });
  {
    const s = pres.addSlide({ masterName: "SECTION_DARK", sectionTitle: "Backup" });
    s.addText("Backup", { placeholder: "kicker" });
    s.addText("The survey, field by field", { placeholder: "title" });
    s.addText("For questions. Each slide gives what we found, the work closest to Dagents, and what that field does better.", { placeholder: "body" });
    notes(s, `Not part of the talk. Use these if someone asks about a particular field.`);
  }
  {
    const s = content("Backup", "Method", "One lens: four questions about every approach");
    const qs = [
      ["Where is it decided?", "In application code, configuration, a policy language, a person, a learned model, or a typed function."],
      ["What does it decide?", "Permit or deny, a transformation, a privacy mechanism, who may take part, or whether to release."],
      ["Where is it enforced?", "At a central store, at each source, where data leaves, or at model release."],
      ["What evidence remains?", "Audit logs, attestations, documentation, provenance. Can the decision be replayed?"],
    ];
    const cw = (W - 2 * M - 0.9) / 4;
    qs.forEach(([h, b], i) => {
      const x = M + i * (cw + 0.3);
      card(s, x, 1.95, cw, 3.2);
      text(s, String(i + 1), x + 0.22, 2.05, 0.6, 0.7, { fontSize: 36, fontFace: "Cambria", bold: true });
      text(s, h, x + 0.22, 2.8, cw - 0.4, 0.7, { fontSize: 16, bold: true });
      text(s, b, x + 0.22, 3.5, cw - 0.4, 1.5, { fontSize: 13, color: HEX.grey });
    });
    text(s, "We also record what happens when the decision point cannot answer (deny or allow), and what the approach is tied to: a domain, application code, or a vendor.", M, 5.5, W - 2 * M, 0.8, { fontSize: 14 });
    notes(s, `The appendix of the paper lists everything we recorded. The questions let us compare a fairness toolkit, a policy engine,
      a federated learning framework and a regulation on the same terms.`);
  }
  {
    const s = content("Backup", "Survey", "Seven fields of related work");
    const cw = (W - 2 * M - 0.9) / 4;
    FAMILIES.list.forEach((f, i) => {
      const col = i % 4, row = Math.floor(i / 4);
      const x = M + col * (cw + 0.3), y = 1.95 + row * 2.45;
      card(s, x, y, cw, 2.2);
      text(s, `${i + 1}`, x + 0.2, y + 0.12, 0.8, 0.4, { fontSize: 14, bold: true, color: HEX.grey });
      text(s, f.name, x + 0.2, y + 0.45, cw - 0.4, 0.7, { fontSize: 15, bold: true });
      text(s, f.examples, x + 0.2, y + 1.15, cw - 0.4, 1.0, { fontSize: 12, color: HEX.grey });
    });
    const x = M + 3 * (cw + 0.3), y = 1.95 + 2.45;
    text(s, `${FAMILIES.total}`, x + 0.2, y + 0.1, cw - 0.4, 1.0, { fontSize: 44, fontFace: "Cambria", bold: true });
    text(s, "works and systems, each checked against Crossref, arXiv or the vendor's documentation", x + 0.2, y + 1.1, cw - 0.4, 1.0, { fontSize: 13, color: HEX.grey });
    notes(s, `The fields are grouped by the problem each was built to solve. The next seven slides give one finding
      per field: what it decides, where it enforces, what it does well, and what it leaves to others.`);
  }
  for (const f of FAMILIES.list) {
    const s = content("Backup", f.short, f.finding);
    card(s, M, 1.95, 7.4, 4.75);
    text(s, "What we found", M + 0.22, 2.1, 7.0, 0.4, { fontSize: 16, bold: true });
    bullets(s, f.points, M + 0.22, 2.6, 7.0, 4.0, { fontSize: 16 });
    card(s, 8.33, 1.95, 4.4, 2.25, { fill: HEX.white });
    text(s, "Closest to Dagents", 8.55, 2.1, 4.0, 0.4, { fontSize: 15, bold: true });
    text(s, f.closest, 8.55, 2.5, 4.0, 1.65, { fontSize: 14 });
    card(s, 8.33, 4.45, 4.4, 2.25, { fill: HEX.white });
    text(s, "Stronger than Dagents at", 8.55, 4.6, 4.0, 0.4, { fontSize: 15, bold: true });
    text(s, f.stronger, 8.55, 5.0, 4.0, 1.65, { fontSize: 14 });
    notes(s, f.notes);
  }
}

// The reference list, in the order the slides cite. Runs last, when every slide has cited.
function references(k) {
  const { pres, content, M, W, HEX, refs } = k;
  const all = refs.list();
  const perColumn = 10;
  const pages = Math.ceil(all.length / (2 * perColumn));
  const cw = (W - 2 * M - 0.4) / 2;
  pres.addSection({ title: "References" });
  for (let p = 0; p < pages; p++) {
    const s = content("References", "References", `References (${p + 1} of ${pages})`);
    for (let c = 0; c < 2; c++) {
      const start = (2 * p + c) * perColumn;
      const items = all.slice(start, start + perColumn);
      if (!items.length) continue;
      s.addText(items.map((r, i) => ({ text: `[${r.n}] ${r.text}`, options: { breakLine: i < items.length - 1, paraSpaceAfter: 4 } })), {
        x: M + c * (cw + 0.4), y: 1.55, w: cw, h: 5.35, fontFace: "Calibri", fontSize: 10, color: HEX.ink, valign: "top", margin: 0, isTextBox: true,
      });
    }
  }
}

module.exports = { references, rules, caseStudy, related, discussion, backup };
