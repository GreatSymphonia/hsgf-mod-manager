<script>
  import { invoke } from "@tauri-apps/api/core";

  let iso = $state("");
  let name = $state("hsgf");
  let jobs = $state(4);
  let workdir = $state("");
  let busy = $state(false);
  let lines = $state([]);
  let steps = $state([]);
  let result = $state(null);
  let error = $state(null);

  function pushLine(line) {
    lines.push(line);
    if (lines.length > 2000) lines = lines.slice(-2000);
  }

  function applyEvent(event) {
    if (event.type === "build-start") {
      result = null;
      error = null;
      steps = (event.steps ?? []).map((id) => ({ id, status: "pending" }));
    } else if (event.type === "step") {
      steps = steps.map((step) =>
        step.id === event.step ? { ...step, status: event.status } : step
      );
    } else if (event.type === "build-done") {
      result = event;
    } else if (event.type === "build-error") {
      error = event.message;
    }
  }

  async function runBuild() {
    if (!iso || busy) return;
    busy = true;
    error = null;
    result = null;
    steps = [];
    lines = [];
    const args = ["build", iso, "--name", name, "--jobs", String(jobs), "--json"];
    if (workdir) args.push("--workdir", workdir);
    try {
      await invoke("run_hsgf", {
        args,
        onEvent: (line) => {
          pushLine(line);
          let event;
          try {
            event = JSON.parse(line);
          } catch {
            return; // not a JSON event line
          }
          if (event && event.type !== undefined) applyEvent(event);
        },
      });
    } catch (err) {
      pushLine(String(err));
      error = String(err);
    } finally {
      busy = false;
    }
  }

  async function showPlan() {
    if (!iso || busy) return;
    busy = true;
    error = null;
    result = null;
    lines = [];
    try {
      await invoke("run_hsgf", { args: ["build", iso, "--list"] });
    } catch (err) {
      pushLine(String(err));
    } finally {
      busy = false;
    }
  }
</script>

<main>
  <h1>HSGF Mod Manager</h1>
  <p class="muted">Build a personal Hot Shots Golf Fore! recompilation from your ISO.</p>

  <section class="form">
    <label>ISO path
      <input type="text" bind:value={iso} placeholder="/path/to/Hot Shots Golf Fore! (USA).iso" />
    </label>
    <div class="row">
      <label>Build name
        <input type="text" bind:value={name} />
      </label>
      <label>Jobs
        <input type="number" min="1" bind:value={jobs} />
      </label>
      <label>Workdir
        <input type="text" bind:value={workdir} placeholder="work/build (default)" />
      </label>
    </div>
    <div class="row">
      <button type="button" onclick={runBuild} disabled={busy || !iso}>Build</button>
      <button type="button" onclick={showPlan} disabled={busy || !iso}>Show plan</button>
    </div>
  </section>

  {#if steps.length}
    <section class="steps">
      <h2>Steps</h2>
      <ul>
        {#each steps as step (step.id)}
          <li class="step-{step.status}">
            <span class="step-id">{step.id}</span>
            <span class="step-status">{step.status}</span>
          </li>
        {/each}
      </ul>
    </section>
  {/if}

  {#if result}
    <section class="result">
      <h2>Build finished</h2>
      <p>Game: <code>{result.game}</code></p>
      <p>Recipe: <code>{result.recipe}</code></p>
    </section>
  {/if}

  {#if error}
    <section class="error">
      <h2>Error</h2>
      <p>{error}</p>
    </section>
  {/if}

  <section class="log">
    <h2>Output</h2>
    <pre>{lines.join("\n")}</pre>
  </section>
</main>
