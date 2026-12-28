// The web UI's pages: the backends compared, the runs, one run, and a full run started or stopped
// (spec/decisions/0040). Everything a run's file holds is written as text, never as HTML.

const page = document.querySelector("#page");
const SVG = "http://www.w3.org/2000/svg";
// While a full run is on, the page asks only this often how far it has got.
const POLL_MS = 5000;
const SECONDS_A_RUN = 51;
// A full run's own rates, and those its ceilings' searches add, over its own rates.
const SEARCHED = 1.85;

const UPSTREAMS = {
  fake: "Each backend's own fake",
  "fake-server": "Through the fake server",
  "llama-cpp": "Through llama.cpp",
};
const MEASURES = [
  { name: "p50", title: "Median answer", note: "Milliseconds past its due time", late: true, unit: "ms" },
  { name: "p99", title: "Slowest 1 in 100", note: "Milliseconds past its due time, at the p99", late: true, unit: "ms" },
  { name: "cpu_ms", title: "CPU a request", note: "Milliseconds of one CPU", unit: "ms" },
  { name: "memory_mib", title: "Highest memory", note: "MiB", unit: "MiB" },
];

let options;
let shown = 0;

async function ask(path, body) {
  const sent = body && {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  };
  const response = await fetch(path, sent);
  const answer = await response.json();
  if (!response.ok) {
    throw new Error(answer.detail);
  }
  return answer;
}

/** An element with these properties and children. */
function el(name, properties = {}, ...children) {
  const made = document.createElement(name);
  for (const [key, value] of Object.entries(properties)) {
    if (key in made) {
      made[key] = value;
    } else {
      made.setAttribute(key, value);
    }
  }
  made.append(...children);
  return made;
}

function draw(name, attributes, text) {
  const made = document.createElementNS(SVG, name);
  for (const [key, value] of Object.entries(attributes)) {
    made.setAttribute(key, value);
  }
  if (text !== undefined) {
    made.textContent = text;
  }
  return made;
}

const nameOf = (backend) => backend ?? "The upstream alone";
// A backend keeps its colour, whichever others are shown.
const colour = (backend) =>
  backend === null ? "var(--ink-2)" : `var(--series-${options.backend.indexOf(backend) + 1})`;

function number(value, places = Math.abs(value) < 10 ? 2 : Math.abs(value) < 100 ? 1 : 0) {
  return value === null || value === undefined
    ? "–"
    : value.toLocaleString("en", { minimumFractionDigits: places, maximumFractionDigits: places });
}

const swatch = (backend) => {
  const made = el("i");
  made.style.background = colour(backend);
  return made;
};

function table(heads, rows) {
  const cell = (tag, content, at) =>
    el(tag, at === 0 ? { className: "name" } : {}, content instanceof Node ? content : String(content));
  return el(
    "div",
    { className: "scroll", tabIndex: 0 },
    el(
      "table",
      {},
      el("thead", {}, el("tr", {}, ...heads.map((head, at) => cell("th", head, at)))),
      el("tbody", {}, ...rows.map((row) => el("tr", {}, ...row.map((each, at) => cell("td", each, at))))),
    ),
  );
}

/** Round steps from 0, or below it, to past `high`. */
function ticks(low, high) {
  const rough = (high - low) / 4 || 1;
  const size = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 2, 5, 10].find((each) => each * size >= rough) * size;
  const found = [];
  for (let at = Math.floor(low / step); found.length === 0 || found.at(-1) < high; at++) {
    found.push(at * step);
  }
  return found;
}

/** One measure at each rate, a line for each target. A rate a target didn't keep up with has no
 * point: its numbers would describe the load generator's queue. */
function chart(measure, panel) {
  const value = (point) => {
    const found = point[measure.name];
    return found === null || !point.sound ? null : measure.late ? found - panel.due_ms : found;
  };
  const lines = panel.targets
    .map(({ backend, points }) => ({
      backend,
      points: points.filter((point) => value(point) !== null).map((point) => [point.rate, value(point)]),
    }))
    .filter((line) => line.points.length > 0);
  const card = el("section", { className: "card" }, el("h3", {}, measure.title), el("p", {}, measure.note));
  if (lines.length === 0) {
    card.append(el("p", {}, "These runs didn't record it."));
    return card;
  }
  const [width, height, left, right, top, bottom] = [560, 260, 48, 16, 10, 40];
  const rates = [...new Set(panel.targets.flatMap(({ points }) => points.map((point) => point.rate)))];
  rates.sort((a, b) => a - b);
  const values = lines.flatMap((line) => line.points.map((point) => point[1]));
  const steps = ticks(Math.min(0, ...values), Math.max(...values));
  const span = Math.log(rates.at(-1) / rates[0]) || 1;
  const x = (rate) =>
    rates.length === 1
      ? (left + width - right) / 2
      : left + 8 + ((width - left - right - 16) * Math.log(rate / rates[0])) / span;
  const y = (each) =>
    height - bottom - ((height - top - bottom) * (each - steps[0])) / (steps.at(-1) - steps[0]);

  const svg = draw("svg", { viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": measure.title });
  for (const step of steps) {
    svg.append(
      draw("line", { class: "grid", x1: left, x2: width - right, y1: y(step), y2: y(step) }),
      draw("text", { x: left - 8, y: y(step) + 4, "text-anchor": "end" }, number(step, step % 1 ? 1 : 0)),
    );
  }
  for (const rate of rates) {
    svg.append(draw("text", { x: x(rate), y: height - bottom + 18, "text-anchor": "middle" }, number(rate, 0)));
  }
  svg.append(
    draw("text", { x: (left + width - right) / 2, y: height - 4, "text-anchor": "middle" }, "Requests a second"),
  );
  const cross = draw("line", { class: "cross", y1: top, y2: height - bottom, visibility: "hidden" });
  svg.append(cross);
  for (const { backend, points } of lines) {
    const path = points.map(([rate, each], at) => `${at ? "L" : "M"}${x(rate)},${y(each)}`).join("");
    const paint = { stroke: colour(backend), "stroke-width": 2, "stroke-linejoin": "round", fill: "none" };
    svg.append(draw("path", { d: path, ...paint }));
    for (const [rate, each] of points) {
      const dot = { cx: x(rate), cy: y(each), r: 4.5, stroke: "var(--surface)", "stroke-width": 2 };
      svg.append(draw("circle", { ...dot, fill: colour(backend) }));
    }
  }
  const tip = el("div", { className: "tip", hidden: true });
  svg.addEventListener("pointermove", (event) => {
    const box = svg.getBoundingClientRect();
    const at = ((event.clientX - box.left) / box.width) * width;
    const rate = rates.reduce((best, each) => (Math.abs(x(each) - at) < Math.abs(x(best) - at) ? each : best));
    const there = lines
      .map(({ backend, points }) => [backend, points.find((point) => point[0] === rate)?.[1]])
      .filter(([, each]) => each !== undefined)
      .sort((a, b) => b[1] - a[1]);
    cross.setAttribute("x1", x(rate));
    cross.setAttribute("x2", x(rate));
    cross.setAttribute("visibility", "visible");
    tip.replaceChildren(
      el("strong", {}, `${number(rate, 0)} a second`),
      el(
        "table",
        {},
        ...there.map(([backend, each]) =>
          el("tr", {}, el("td", {}, swatch(backend), nameOf(backend)), el("td", {}, `${number(each)} ${measure.unit}`)),
        ),
      ),
    );
    tip.hidden = false;
    const middle = svg.offsetLeft + (x(rate) / width) * box.width;
    tip.style.top = `${card.querySelector("svg").getBoundingClientRect().top - card.getBoundingClientRect().top}px`;
    tip.style.left =
      x(rate) > width / 2 ? `${Math.max(0, middle - tip.offsetWidth + 4)}px` : `${middle + 28}px`;
  });
  svg.addEventListener("pointerleave", () => {
    tip.hidden = true;
    cross.setAttribute("visibility", "hidden");
  });
  card.append(svg, tip);
  return card;
}

/** The highest rate each target served, as bars. */
function ceilings(panel) {
  const found = panel.targets.filter((target) => target.ceiling);
  if (found.length === 0) {
    return "";
  }
  const most = Math.max(...found.map((target) => target.ceiling.rate ?? 0), 1);
  const [width, left, line] = [560, 150, 30];
  const svg = draw("svg", { viewBox: `0 0 ${width} ${found.length * line}`, role: "img", "aria-label": "Ceilings" });
  found.forEach(({ backend, ceiling }, at) => {
    const long = ((width - left - 90) * (ceiling.rate ?? 0)) / most;
    const [up, down] = [at * line + 6, at * line + 24];
    svg.append(draw("text", { x: left - 10, y: up + 13, "text-anchor": "end", class: "value" }, nameOf(backend)));
    if (long > 0) {
      const shape = `M${left},${up}H${left + long - 4}q4,0 4,4V${down - 4}q0,4 -4,4H${left}Z`;
      svg.append(draw("path", { d: shape, fill: colour(backend) }));
    }
    const text = ceiling.rate === null ? ceiling.text : number(ceiling.rate, 0);
    svg.append(draw("text", { x: left + long + 8, y: up + 13, class: "value" }, text));
  });
  const note = "The highest rate served in time, in requests a second";
  return el("section", { className: "card" }, el("h3", {}, "Ceiling"), el("p", {}, note), svg);
}

function numbers(panel) {
  const heads = ["Target", "Requests a second", "Outcome", "Runs", "Median, ms", "p99, ms", "First piece, ms"];
  heads.push("Token lateness p99, ms", "CPU a request, ms", "Highest memory, MiB");
  const outcome = (point) => {
    if (point.stopped) {
      return "The backend stopped";
    }
    if (!point.sound) {
      return "Didn't keep up";
    }
    return point.served === point.runs || point.rate === null ? "Served" : "Served late";
  };
  return table(
    heads,
    panel.targets.flatMap(({ backend, points }) =>
      points.map((point) => [
        el("span", {}, swatch(backend), ` ${nameOf(backend)}`),
        point.rate === null ? "One at a time" : number(point.rate, 0),
        outcome(point),
        point.runs,
        ...["p50", "p99", "first", "late_p99", "cpu_ms", "memory_mib"].map((name) => number(point[name])),
      ]),
    ),
  );
}

function pick(text, choices, chosen, change) {
  const list = el("select", {}, ...choices.map(([value, name]) => el("option", { value }, name)));
  list.value = chosen;
  list.addEventListener("change", () => change(list.value));
  return el("label", { className: "field" }, text, list);
}

async function comparePage(query) {
  const sets = await ask("api/sets");
  if (sets.length === 0) {
    return [el("h2", {}, "No runs yet"), el("p", {}, "Start one, and it shows here.")];
  }
  const set = sets.find((each) => each.id === query.get("set")) ?? sets[0];
  const panels = await ask(`api/compare?set=${encodeURIComponent(set.id)}`);
  const key = (panel) => `${panel.upstream}/${panel.workload}`;
  const panel = panels.find((each) => key(each) === query.get("panel")) ?? panels[0];
  const go = (changed) => {
    location.hash = `compare?${new URLSearchParams({ set: set.id, panel: key(panel), ...changed })}`;
  };
  const due = panel.due_ms === null ? "" : ` Each answer is due ${number(panel.due_ms, 0)} ms after it's asked for.`;
  const rated = panel.targets.some(({ points }) => points.some((point) => point.rate !== null));
  return [
    el("h2", {}, "The backends compared"),
    el("p", { className: "note" }, `Made on: ${set.machine ?? "a machine that wasn't described"}.${due}`),
    el(
      "div",
      { className: "row" },
      pick(
        "Runs",
        sets.map((each) => [each.id, `${each.id} (${each.runs} runs)`]),
        set.id,
        (value) => go({ set: value }),
      ),
      pick(
        "Workload",
        panels.map((each) => [key(each), `${each.workload}, ${UPSTREAMS[each.upstream].toLowerCase()}`]),
        key(panel),
        (value) => go({ panel: value }),
      ),
    ),
    el(
      "ul",
      { className: "key" },
      ...panel.targets.map(({ backend }) => el("li", {}, swatch(backend), nameOf(backend))),
    ),
    el("p", { className: "note" }, "A backend without a point at a rate didn't keep up with it."),
    el(
      "div",
      { className: "charts" },
      ...(rated ? MEASURES.map((measure) => chart(measure, panel)) : []),
      ceilings(panel),
    ),
    numbers(panel),
  ];
}

async function runsPage() {
  const runs = await ask("api/runs");
  const heads = ["Run", "Workload", "Upstream", "Requests a second", "Median, ms", "p99, ms", "Requests", "Not 200"];
  const made = (run) => [
    el("a", { href: `#run/${run.id}` }, `${run.started_at.slice(0, 16).replace("T", " ")} ${nameOf(run.backend)}`),
    run.workload,
    run.upstream,
    run.rate === null ? "One at a time" : number(run.rate, 0),
    number(run.p50),
    number(run.p99),
    number(run.requests, 0),
    number(run.requests - run.good, 0),
  ];
  const holder = el("div");
  const find = el("input", { type: "text", placeholder: "go-gin stream-20" });
  const show = () => {
    const words = find.value.toLowerCase().split(/\s+/);
    const found = runs.filter((run) => words.every((word) => run.id.toLowerCase().includes(word)));
    const some = found.slice(0, 200);
    const count = `${number(found.length, 0)} runs${found.length > some.length ? ", the newest 200 shown" : ""}`;
    holder.replaceChildren(el("p", { className: "note" }, count), table(heads, some.map(made)));
  };
  find.addEventListener("input", show);
  show();
  const field = el("label", { className: "field" }, "Find by name", find);
  return [el("h2", {}, "Runs"), el("div", { className: "row" }, field), holder];
}

async function runPage(id) {
  const run = await ask(`api/runs/${encodeURIComponent(id)}`);
  const { results, workload } = run;
  const facts = [
    ["Machine", run.machine.description ?? "Not described"],
    ["Started", run.started_at],
    ["Commit", `${run.repository.commit}${run.repository.dirty ? ", with changes not committed" : ""}`],
    ["Requests a second", workload.rate_per_s ?? "One at a time"],
    ["Requests", number(results.requests, 0)],
    ["Statuses", Object.entries(results.statuses).map(([status, count]) => `${status}: ${number(count, 0)}`).join(", ")],
    ["Latency p50, p95 and p99, ms", ["p50", "p95", "p99"].map((each) => number(results.latency_ms[each])).join(", ")],
    ["First piece p50, ms", number(results.first_byte_ms?.p50)],
  ];
  return [
    el("h2", {}, nameOf(run.backend?.service ?? null)),
    el("p", { className: "note" }, id),
    table(["What", "Value"], facts),
    el("h3", {}, "The run's file, without the load generator's own output"),
    el("pre", { tabIndex: 0 }, JSON.stringify(run, null, 2)),
  ];
}

function duration(form) {
  const runs = form.upstream.reduce(
    (sum, upstream) => sum + form.backend.length + (upstream === "fake" ? 0 : 1),
    0,
  );
  const rates = form.workload.reduce(
    (sum, name) => sum + (form.rate.length || options.rates[name].length * SEARCHED),
    0,
  );
  const minutes = (runs * rates * form.passes * SECONDS_A_RUN) / 60;
  return minutes < 90 ? `${Math.max(1, Math.round(minutes))} minutes` : `${number(minutes / 60, 1)} hours`;
}

async function startPage(_, mine) {
  const status = await ask("api/status");
  const log = el("pre", { tabIndex: 0 }, status.lines.join("\n"));
  const problem = el("p", { role: "alert" });
  const send = (path, body) => async () => {
    try {
      await ask(path, body());
      await render();
    } catch (error) {
      problem.textContent = `It wasn't done: ${error.message}.`;
    }
  };
  if (status.running) {
    const stop = el("button", {}, "Stop the run");
    stop.addEventListener("click", send("api/stop", () => ({})));
    const poll = async () => {
      if (mine !== shown) {
        return;
      }
      const now = await ask("api/status");
      if (mine !== shown) {
        return;
      }
      if (!now.running) {
        await render();
        return;
      }
      log.textContent = now.lines.join("\n");
      setTimeout(poll, POLL_MS);
    };
    setTimeout(poll, POLL_MS);
    return [
      el("h2", {}, "A full run is on"),
      el("p", { className: "note" }, "Leave the machine alone until it ends. If you stop it, you can go on with it later."),
      el("div", { className: "row" }, stop),
      problem,
      log,
    ];
  }
  const boxes = (name, title, label = (value) => value) =>
    el(
      "fieldset",
      {},
      el("legend", {}, title),
      ...options[name].map((value) =>
        el("label", { className: "box" }, el("input", { type: "checkbox", name, value, checked: true }), label(value)),
      ),
    );
  const rates = el("input", { type: "text", placeholder: "100, 500", id: "rates" });
  const passes = el("input", { type: "number", min: 1, max: 10, value: options.passes });
  const start = el("button", { className: "main" }, "Start the run");
  const resume = el("button", {}, "Go on with the last one");
  const about = el("p", { className: "note" });
  const form = el(
    "form",
    {},
    boxes("backend", "Backends"),
    boxes("upstream", "Answers come from", (value) => UPSTREAMS[value]),
    boxes("workload", "Workloads"),
    el(
      "div",
      { className: "row" },
      el("label", { className: "field" }, "Requests a second (empty: every rate, and each ceiling)", rates),
      el("label", { className: "field" }, "Passes", passes),
    ),
  );
  const chosen = () => ({
    ...Object.fromEntries(
      ["backend", "upstream", "workload"].map((name) => [
        name,
        [...form.querySelectorAll(`[name=${name}]:checked`)].map((box) => box.value),
      ]),
    ),
    rate: rates.value.split(/[\s,]+/).filter(Boolean).map(Number),
    passes: passes.valueAsNumber,
  });
  const update = () => {
    const now = chosen();
    const ready = now.backend.length && now.upstream.length && now.workload.length && now.passes >= 1;
    start.disabled = !ready || now.rate.some((rate) => !Number.isInteger(rate) || rate < 1);
    about.textContent = start.disabled
      ? "Choose at least one of each, and whole numbers."
      : `It takes about ${duration(now)}. Keep the machine awake, on power and otherwise idle.`;
  };
  form.addEventListener("input", update);
  form.addEventListener("submit", (event) => event.preventDefault());
  update();
  start.addEventListener("click", send("api/start", chosen));
  resume.addEventListener("click", send("api/start", () => ({ resume: true })));
  const last = status.exit_code === null ? [] : [el("h3", {}, `The last run ended with code ${status.exit_code}`), log];
  return [el("h2", {}, "Start a run"), form, about, el("div", { className: "row" }, start, resume), problem, ...last];
}

const PAGES = { compare: comparePage, runs: runsPage, start: startPage };

async function render() {
  const mine = ++shown;
  const [path, query = ""] = location.hash.slice(1).split("?");
  const id = path.startsWith("run/") ? decodeURIComponent(path.slice(4)) : null;
  const name = id ? "runs" : path in PAGES ? path : "compare";
  for (const link of document.querySelectorAll("nav a")) {
    link.toggleAttribute("aria-current", link.hash === `#${name}`);
  }
  try {
    options ??= await ask("api/options");
    const status = await ask("api/status");
    document.querySelector("#busy").hidden = !status.running;
    const made = id ? await runPage(id) : await PAGES[name](new URLSearchParams(query), mine);
    if (mine === shown) {
      page.replaceChildren(...made);
    }
  } catch (error) {
    if (mine === shown) {
      page.replaceChildren(el("p", { role: "alert" }, `The page couldn't be read: ${error.message}.`));
    }
  }
}

window.addEventListener("hashchange", render);
render();
