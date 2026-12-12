import { expect, test } from "@playwright/test";
import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import { once } from "node:events";
import {
  cpSync,
  mkdtempSync,
  readdirSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { resolve } from "node:path";
import { createInterface } from "node:readline";

test("the desktop shell opens the bundled shacl-py catalogue", async ({
  page,
}) => {
  const bin = readdirSync("src-tauri/binaries").find((name) =>
    name.startsWith("ds-reader-"),
  )!;
  let viewer: ChildProcessWithoutNullStreams | undefined;
  let exit: Promise<unknown> | undefined;
  const outbound: string[] = [];
  const root = mkdtempSync(resolve(tmpdir(), "ds-view-catalogue-"));
  cpSync("tests/fixtures/catalogue", root, { recursive: true });
  try {
    await page.exposeFunction(
      "desktopIPC",
      async (command: string, args: { initial?: boolean; url?: string }) => {
        if (command === "plugin:opener|open_url") {
          outbound.push(args.url!);
          return;
        }
        if (command === "finish_open") return;
        if (command === "viewer_alive") return viewer?.exitCode === null;
        if (command === "build_info")
          return readFileSync(".reader-build/build-info.json", "utf8");
        if (command !== "open_project")
          throw new Error(`Unknown command ${command}`);
        if (args.initial || viewer) return null;
        viewer = spawn(resolve("src-tauri/binaries", bin), ["--view", root], {
          env: { ...process.env, DS_VIEW_DEBUG_STACKS: "1" },
        });
        viewer.stderr.on("data", (part) => process.stderr.write(part));
        exit = once(viewer, "exit");
        const output = createInterface({ input: viewer.stdout });
        for await (const line of output) return JSON.parse(line);
        throw new Error("Viewer exited before opening the fixture");
      },
    );
    await page.addInitScript(() => {
      if (window !== window.top) return;
      Object.assign(window, {
        __TAURI_INTERNALS__: {
          invoke: (cmd: string, args: object) =>
            (
              window as unknown as {
                desktopIPC: (c: string, a: object) => unknown;
              }
            ).desktopIPC(cmd, args),
        },
      });
    });
    await page.goto("/");
    await page.getByRole("button", { name: "About" }).click();
    const info = JSON.parse(
      readFileSync(".reader-build/build-info.json", "utf8"),
    );
    for (const value of Object.values(info)) {
      await expect(page.getByRole("dialog")).toContainText(String(value));
    }
    await page.getByRole("button", { name: "Close", exact: true }).click();
    await page.getByRole("button", { name: "Open project folder" }).click();
    const catalogue = page.frameLocator('iframe[title="Project catalogue"]');
    await expect(
      catalogue.getByRole("heading", { name: "Reference list" }),
    ).toBeVisible({ timeout: 60000 });
    await expect(page.getByRole("button", { name: "Refresh" })).toBeEnabled();
    await catalogue.getByRole("link", { name: "Tidal cycles" }).click();
    await expect(catalogue.locator(".refdrawer")).toContainText("Tidal cycles");
    await catalogue
      .locator('.refdrawer a[href="https://example.org/tides"]')
      .click();
    await expect.poll(() => outbound).toEqual(["https://example.org/tides"]);
    await expect(
      catalogue.getByRole("link", { name: "Open in Papers" }),
    ).toHaveCount(0);
    await catalogue.getByRole("link", { name: "Close", exact: true }).click();
    await catalogue
      .locator(".study header")
      .getByRole("link", { name: /Papers/ })
      .click();
    await expect(
      catalogue.getByRole("heading", { name: "Shoreline survey" }),
    ).toBeVisible();
    await expect(
      catalogue.getByRole("heading", { name: "Station readings" }),
    ).toBeVisible();
    await catalogue.getByRole("link", { name: "readings.csv" }).click();
    await expect(catalogue.locator(".drawer")).toContainText("readings.csv");
    await catalogue.getByRole("link", { name: "Close", exact: true }).click();
    await catalogue.getByRole("link", { name: /^Figures/ }).click();
    await expect(catalogue.locator("figcaption")).toContainText(
      "Station comparison",
    );
    const metadata = resolve(root, "metadata.yaml");
    writeFileSync(
      metadata,
      readFileSync(metadata, "utf8").replace(
        "Station comparison",
        "Updated station comparison",
      ),
    );
    await page.getByRole("button", { name: "Refresh" }).click();
    await expect(catalogue.locator("figcaption")).toContainText(
      "Updated station comparison",
      { timeout: 20000 },
    );
    await catalogue
      .getByRole("link", { name: "Raw metadata", exact: true })
      .click();
    await expect(catalogue.locator("article pre").first()).toContainText(
      "dataset_links:",
    );
    await catalogue
      .locator(".study header")
      .getByRole("link", { name: "Graph" })
      .click();
    // The frozen runtime loads the graph component on its first visit.
    const graph = catalogue.getByRole("group", {
      name: "Network of catalogue records",
    });
    await expect(graph.locator("a.node").first()).toBeVisible({
      timeout: 45000,
    });
    await page.getByRole("button", { name: "Open project folder" }).click(); // cancel
    await expect(
      catalogue.getByRole("heading", { name: "Network graph" }),
    ).toBeVisible();
  } catch (error) {
    const frame = page
      .frames()
      .find((candidate) => candidate !== page.mainFrame());
    if (frame)
      console.error(
        await frame
          .locator("body")
          .innerText({ timeout: 3000 })
          .catch(() => "Viewer disconnected"),
      );
    throw error;
  } finally {
    viewer?.stdin.end();
    await exit;
    rmSync(root, { recursive: true, force: true });
  }
});

test("failed, stalled and exited viewers support retry without losing the previous project", async ({
  page,
}) => {
  await page.clock.install();
  await page.route("http://127.0.0.1:8502/**", (route) => {
    const path = new URL(route.request().url()).pathname;
    const action = path === "/bad/" ? "failed" : "ready";
    return route.fulfill({
      contentType: "text/html",
      body:
        "<h1>" +
        path +
        "</h1>" +
        (path === "/stall/"
          ? ""
          : '<script>parent.postMessage({source:"ds-view", action:"' +
            action +
            '", value:"Invalid manifest"}, "*")</script>'),
    });
  });
  const calls: string[] = [];
  let alive = true;
  const folders = ["original", "bad", "stall", "replacement", "restored"];
  await page.exposeFunction(
    "sessionIPC",
    (cmd: string, args: { retry?: boolean; accept?: boolean }) => {
      if (cmd === "open_project") {
        const name = folders.shift()!;
        calls.push((args.retry ? "retry " : "open ") + name);
        return {
          title: "Test",
          name,
          url: "http://127.0.0.1:8502/" + name + "/",
        };
      }
      if (cmd === "finish_open") calls.push(args.accept ? "accept" : "abort");
      if (cmd === "viewer_alive") return alive;
    },
  );
  await page.addInitScript(() => {
    if (window !== window.top) return;
    Object.assign(window, {
      __TAURI_INTERNALS__: {
        invoke: (cmd: string, args: object) =>
          (window as any).sessionIPC(cmd, args),
      },
    });
  });
  await page.goto("/");
  const active = page.locator(".project-name");
  await expect(active).toHaveText("original");
  await page.getByText("Open project folder").click();
  await expect(page.getByRole("alert")).toContainText("Invalid manifest");
  await expect(active).toHaveText("original");
  await page.getByText("Open project folder").click();
  await expect(page.frameLocator(".loading-frame").locator("h1")).toHaveText(
    "/stall/",
  );
  await page.clock.fastForward(61000);
  await expect(page.getByRole("alert")).toContainText("60 seconds");
  await expect(active).toHaveText("original");
  await page.getByRole("button", { name: "Retry" }).click();
  await expect(active).toHaveText("replacement");
  alive = false;
  await page.clock.fastForward(2100);
  await expect(page.getByRole("alert")).toContainText("stopped");
  alive = true;
  await page.getByRole("button", { name: "Retry" }).click();
  await expect(active).toHaveText("restored");
  expect(calls).toEqual([
    "open original",
    "accept",
    "open bad",
    "abort",
    "open stall",
    "abort",
    "retry replacement",
    "accept",
    "retry restored",
    "accept",
  ]);
});
