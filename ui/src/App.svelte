<script>
  import { invoke } from "@tauri-apps/api/core";
  import { open } from "@tauri-apps/plugin-dialog";

  let iso = $state("");
  let name = $state("hsgf");
  let jobs = $state(4);
  let workdir = $state("");
  let busy = $state(false);
  let lines = $state([]);
  let steps = $state([]);
  let result = $state(null);
  let error = $state(null);
  let logEl = $state();

  const settled = $derived(
    steps.filter((s) => s.status === "done" || s.status === "skipped").length
  );

  $effect(() => {
    // Follow the log tail as new lines arrive.
    lines.length;
    if (logEl) logEl.scrollTop = logEl.scrollHeight;
  });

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

  async function browseIso() {
    const selected = await open({
      title: "Select Hot Shots Golf Fore! ISO",
      filters: [{ name: "PS2 disc", extensions: ["iso", "bin", "cue"] }],
      multiple: false,
      directory: false,
    });
    if (typeof selected === "string") iso = selected;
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
  <header class="head">
    <h1>HSGF Mod Manager</h1>
    <p class="muted">Build a personal Hot Shots Golf Fore! recompilation from your ISO.</p>
  </header>

  <section class="card">
    <div class="field">
      <label for="iso">ISO path</label>
      <div class="iso-row">
        <input
          id="iso"
          type="text"
          bind:value={iso}
          placeholder="/path/to/Hot Shots Golf Fore! (USA).iso"
          spellcheck="false"
        />
        <button type="button" class="secondary" onclick={browseIso}>Browse…</button>
      </div>
    </div>

    <div class="grid">
      <div class="field">
        <label for="name">Build name</label>
        <input id="name" type="text" bind:value={name} />
      </div>
      <div class="field jobs">
        <label for="jobs">Jobs</label>
        <input id="jobs" type="number" min="1" bind:value={jobs} />
      </div>
      <div class="field">
        <label for="workdir">Workdir</label>
        <input id="workdir" type="text" bind:value={workdir} placeholder="work/build (default)" />
      </div>
    </div>

    <div class="actions">
      <button class="primary" onclick={runBuild} disabled={busy || !iso}>Build</button>
      <button class="secondary" onclick={showPlan} disabled={busy || !iso}>Show plan</button>
      {#if busy}<span class="hint">Working…</span>{/if}
    </div>
  </section>

  {#if steps.length}
    <section class="card">
      <div class="card-head">
        <h2>Steps</h2>
        <span class="muted">{settled}/{steps.length}</span>
      </div>
      <ol class="steps">
        {#each steps as step (step.id)}
          <li class="step {step.status}">
            <span class="dot" aria-hidden="true"></span>
            <span class="step-id">{step.id}</span>
            <span class="step-status">{step.status}</span>
          </li>
        {/each}
      </ol>
    </section>
  {/if}

  {#if result}
    <section class="card result">
      <h2>Build finished</h2>
      <p>Game: <code>{result.game}</code></p>
      <p>Recipe: <code>{result.recipe}</code></p>
    </section>
  {/if}

  {#if error}
    <section class="card error">
      <h2>Error</h2>
      <p>{error}</p>
    </section>
  {/if}

  <section class="card">
    <div class="card-head">
      <h2>Output</h2>
      <button class="ghost" onclick={() => (lines = [])} disabled={!lines.length || busy}>
        Clear
      </button>
    </div>
    <pre class="log" bind:this={logEl}>{lines.length ? lines.join("\n") : "No output yet."}</pre>
  </section>
</main>
