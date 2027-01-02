import { useLayoutEffect } from "react";

import { CopyButton } from "../CopyButton";
import { Diagram } from "../Mermaid";
import { StepArt, type StepArtKind } from "../StepArt";
import { Topology } from "../Topology";
import { DEMOS, INSTALL_COMMAND, PYPI_URL, REPO_URL, demoHref } from "../config";
import { BUILD_GUIDE } from "../guide";
import { GUIDE, firstDiagram } from "../learn";
import { href } from "../router";

const STEPS: { title: string; art: StepArtKind; text: string }[] = [
  {
    title: "Local agents",
    art: "agents",
    text: "An LMA runs next to each data source. It profiles the data, runs local jobs, and checks every request before data is read, used for training or sent out."
  },
  {
    title: "A coordinator",
    art: "coordinator",
    text: "The GMA registers the local agents, plans federated rounds and combines their results. A candidate model must pass its release gates, and a named person must approve it, before it can be used."
  },
  {
    title: "Typed planners",
    art: "planners",
    text: "Decisions such as which protection a request needs, whether a site accepts a job, or who may approve a release, are made by pure OCaml functions. The services call them through a command-line tool and apply the result."
  }
];

const PARTS = [
  {
    part: "Agents",
    folder: "dagents/",
    purpose: "The Python framework, released on PyPI as dagents: the LMA and GMA services, and the client and tokens they call each other with"
  },
  { part: "Planners", folder: "bindings/ocaml/", purpose: "The OCaml decision modules and the dagentsc tool" },
  { part: "Framework services", folder: "services/", purpose: "Core, pipeline and model services, and their Spring Boot versions" },
  { part: "Stroke triage demo", folder: "apps/healthcare-demo/", purpose: "Example application on the LMA and GMA APIs: per-hospital stores, governance and federated training" },
  { part: "NL2SQL demo", folder: "services/nl2sql-demo/", purpose: "Example application: validation and planning" },
  { part: "Documentation", folder: "docs/", purpose: "The learning guide, architecture notes and the endpoint list" }
];

const STATUS = [
  "The Python framework is released on PyPI as the package dagents, an alpha. On Linux x86_64, Linux aarch64 and macOS arm64 the package includes the planner. On other platforms the Guard denies every request until DAGENTSC_BIN or dagentsc on PATH provides one. The framework services, the Spring services and the demos are not in the package.",
  "The agents deliver messages in memory. By default the GMA keeps its site enrolments, its rounds and the training updates of running rounds in memory, so a restart loses a round in progress. With a database, an LMA keeps its audit chain and job log in Postgres, and the GMA can keep its model registry, audit chain, rounds, site enrolments and, if the operator chooses, training updates there. Such a GMA recovers after a restart, and the study goes on. Recovery assumes one GMA process with one uvicorn worker. A round that a restart cut during its dispatch is closed and runs again under a new id. With a database, the stroke demo keeps each hospital's records in its own Postgres schema; without one, in memory. Its GMA keeps its rounds in memory.",
  "The GMA can send each round's jobs to the LMAs over their HTTP APIs and combine training updates through a model kind the application contributes. It is not a secure-aggregation protocol: the GMA sees each site's clipped update. The in-process engine is a simulator for tests and the getting-started example.",
  "The LMA and GMA accept bearer tokens with fixed scopes. The framework services check no identity, so they belong on a private network.",
  "Each agent records its planner's decisions and refusals in an audit chain, and signs each record when it has a signing key. Removing the newest records, or replacing a whole chain with an unsigned one, shows only when the last digest and the counts are also kept somewhere else. Round manifests are not signed.",
  "The Guard's noise comes from a secret key. It is not calibrated to a privacy budget, so it does not give differential privacy.",
  "The stroke demo calls one LMA per hospital and a GMA only through their HTTP APIs. On the published demo, and locally by default, the agents run inside the demo's server and are called without a socket. With the network option of the local start script, in Docker Compose and in one CI test they run as separate processes, called by the same client code. Such a run on one machine can add a fourth hospital while it runs: core-service renders the new LMA's Compose file, the app starts it, and the GMA accepts only the address it was configured to accept.",
  "Kubernetes manifests and Docker Compose files are generated and tested, but CI deploys neither.",
  "The stroke demo's store and isolation tests run in CI against PostgreSQL 16. The tests that need the pagila sample database are skipped in CI."
];

export function Home({ anchor }: { anchor: string | null }) {
  useLayoutEffect(() => {
    if (anchor) document.getElementById(anchor)?.scrollIntoView();
    else window.scrollTo(0, 0);
  }, [anchor]);

  const layers = firstDiagram("03-architecture.md");
  const steps = GUIDE.filter((page) => page.slug !== "" && page.slug !== "references");
  const buildSteps = BUILD_GUIDE.filter((page) => page.slug !== "");

  return (
    <div className="home">
      <section className="hero">
        <div className="hero-text">
          <p className="eyebrow">Open-source framework</p>
          <h1>Dagents</h1>
          <p className="lead">
            A framework for running analytics and machine learning across many data sources without
            moving the data.
          </p>
          <p className="ds-note ds-measure">
            Each data source runs a local agent. A coordinator combines their results. A typed planner
            decides what each request may see, and every decision is recorded.
          </p>
          <div className="actions">
            <a className="ds-btn ds-btn--primary" href={href("learn")}>
              Start learning
            </a>
            <a className="ds-btn" href={href("guide")}>
              Build an application
            </a>
            <a className="ds-btn" href={demoHref("healthcare-demo")}>
              Try the stroke demo
            </a>
            <a className="ds-btn" href={REPO_URL}>
              View on GitHub
            </a>
          </div>
          <div className="install">
            <p className="install-label">Install the Python framework from PyPI:</p>
            <div className="code-block" data-copy-scope>
              <CopyButton />
              <pre className="ds-code">
                <code>{INSTALL_COMMAND}</code>
              </pre>
            </div>
            <p className="ds-note">
              The package is an alpha, so its APIs can change before version 1.0.0. See{" "}
              <a href={href("guide/00-install")}>Install the package</a> for the extras and the
              platforms whose package includes the planner, or <a href={PYPI_URL}>dagents on PyPI</a>.
            </p>
          </div>
        </div>
        <Topology />
      </section>

      <section id="how-it-works" className="block">
        <h2>How it works</h2>
        <ol className="steps">
          {STEPS.map((step, index) => (
            <li key={step.title}>
              <span className="step-index" aria-hidden="true">
                {String(index + 1).padStart(2, "0")}
              </span>
              <StepArt kind={step.art} />
              <h3>{step.title}</h3>
              <p>{step.text}</p>
            </li>
          ))}
        </ol>
        {layers && (
          <Diagram
            source={layers}
            caption="Applications call the runtime over HTTP. The runtime asks the planners for decisions."
          />
        )}
        <p>
          <a href={href("learn/03-architecture")}>Read how Dagents is built</a>
        </p>
      </section>

      <section id="demos" className="block">
        <h2>Demos</h2>
        <div className="cards">
          {DEMOS.map((demo) => (
            <article className="ds-panel card" key={demo.slug}>
              <div className="ds-panel-body">
                <h3>{demo.name}</h3>
                <p>{demo.summary}</p>
                <ul className="plain-list">
                  {demo.tryThis.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
                <p className="ds-note">{demo.data}</p>
                <div className="actions">
                  <a className="ds-btn ds-btn--primary" href={demoHref(demo.slug)}>
                    Open the demo
                  </a>
                  <a className="ds-btn" href={demo.source}>
                    Source
                  </a>
                </div>
              </div>
            </article>
          ))}
        </div>
      </section>

      <section id="learn" className="block">
        <h2>Learn</h2>
        <p className="ds-note ds-measure">
          A step-by-step guide to federated learning, data governance and the Dagents APIs, with
          videos, papers and exercises.
        </p>
        <ol className="guide-list">
          {steps.map((page) => (
            <li key={page.slug}>
              <a href={href(`learn/${page.slug}`)}>{page.title}</a>
            </li>
          ))}
        </ol>
        <p>
          <a href={href("learn/references")}>All references</a>
        </p>
        <p>
          <a href={href("resources")}>Slide decks and reports</a> we used to teach the framework, as
          PowerPoint files and PDFs.
        </p>
      </section>

      <section id="build" className="block">
        <h2>Build an application</h2>
        <p className="ds-note ds-measure">
          A step-by-step method for using Dagents in your own application, with a small worked
          example of two stores. Each step has the code, the command to run and the output to expect.
        </p>
        <ol className="guide-list">
          {buildSteps.map((page) => (
            <li key={page.slug}>
              <a href={href(`guide/${page.slug}`)}>{page.title}</a>
            </li>
          ))}
        </ol>
        <p>
          <a href={href("guide")}>Choose one of the three ways to build on Dagents</a>
        </p>
      </section>

      <section id="repository" className="block">
        <h2>What is in the repository</h2>
        <div className="ds-table-scroll">
          <table className="ds-table">
            <thead>
              <tr>
                <th>Part</th>
                <th>Folder</th>
                <th>Purpose</th>
              </tr>
            </thead>
            <tbody>
              {PARTS.map((row) => (
                <tr key={row.folder}>
                  <td>{row.part}</td>
                  <td>
                    <a className="ds-mono" href={`${REPO_URL}/tree/main/${row.folder}`}>
                      {row.folder}
                    </a>
                  </td>
                  <td>{row.purpose}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <section id="status" className="block">
        <h2>Current status</h2>
        <ul className="plain-list">
          {STATUS.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      </section>
    </div>
  );
}
