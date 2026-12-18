#!/usr/bin/env node
// Вход bb harness в модель из консоли сервера — без веб-интерфейса bb и SSH-туннеля.
//
//   docker compose exec bb bb-sign-in                    подписка Claude (Pro/Max)
//   docker compose exec bb bb-sign-in openai-codex       подписка ChatGPT (Plus/Pro)
//   docker compose exec bb bb-sign-in anthropic key      API-ключ (ввод не отображается)
//   docker compose exec bb bb-sign-in list               куда уже выполнен вход
//   docker compose exec bb bb-sign-in models             доступные модели (для BB_MODEL в .env)
//
// Для подписки скрипт печатает ссылку: её открывает владелец аккаунта в своём браузере, входит
// и присылает код, который покажет провайдер (у Anthropic — вида code#state). Код вставляется сюда.
// Скрипт вызывает RPC плагина bb harness: signIns.start / step / answer / setKey / list.
"use strict";
const { execFileSync } = require("node:child_process");
const { mkdtempSync, writeFileSync, rmSync } = require("node:fs");
const { tmpdir } = require("node:os");
const { join } = require("node:path");
const readline = require("node:readline");

const dir = mkdtempSync(join(tmpdir(), "bb-sign-in-"));
process.on("exit", () => rmSync(dir, { recursive: true, force: true }));

function rpc(method, input) {
  const file = join(dir, "input.json");
  writeFileSync(file, JSON.stringify(input), { mode: 0o600 });
  try {
    const out = execFileSync("bb", ["plugin", "rpc", "call", "bb--harness", method, "--input-file", file, "--json"], {
      encoding: "utf8",
      stdio: ["ignore", "pipe", "pipe"], // ошибку bb печатает main() один раз
    });
    return JSON.parse(out);
  } finally {
    rmSync(file, { force: true });
  }
}

function ask(question, hidden) {
  return new Promise((resolve) => {
    if (!hidden || !process.stdin.isTTY) {
      const rl = readline.createInterface({ input: process.stdin, output: process.stdout });
      rl.question(question, (answer) => {
        rl.close();
        resolve(answer.trim());
      });
      return;
    }
    process.stdout.write(question);
    let value = "";
    process.stdin.setRawMode(true);
    process.stdin.resume();
    process.stdin.setEncoding("utf8");
    const onData = (chunk) => {
      for (const ch of chunk) {
        if (ch === "\r" || ch === "\n") {
          process.stdin.setRawMode(false);
          process.stdin.pause();
          process.stdin.off("data", onData);
          process.stdout.write("\n");
          resolve(value.trim());
          return;
        }
        if (ch === "\u0003") process.exit(130); // Ctrl+C
        value = ch === "\u007f" ? value.slice(0, -1) : value + ch;
      }
    };
    process.stdin.on("data", onData);
  });
}

async function subscription(provider) {
  let step = rpc("signIns.start", { provider, kind: "subscription" });
  let shownUrl = null;
  let shownDevice = null;
  while (step.status === "waiting") {
    if (step.authUrl && step.authUrl.url !== shownUrl) {
      shownUrl = step.authUrl.url;
      console.log(`\nОткройте ссылку в браузере и войдите в аккаунт:\n\n${shownUrl}\n`);
      if (step.authUrl.instructions) console.log(step.authUrl.instructions);
    }
    if (step.deviceCode && step.deviceCode.userCode !== shownDevice) {
      shownDevice = step.deviceCode.userCode;
      console.log(`\nОткройте ${step.deviceCode.verificationUri} и введите код ${shownDevice}\n`);
    }
    for (const note of step.notes || []) console.log(note.message);
    if (step.prompt) {
      const options = step.prompt.options || [];
      for (const option of options) console.log(`  ${option.id} — ${option.label}`);
      const value = await ask(`${step.prompt.message} `, step.prompt.type === "secret");
      step = rpc("signIns.answer", { id: step.id, promptId: step.prompt.id, value });
    } else {
      if (step.progress) console.log(step.progress);
      step = rpc("signIns.step", { id: step.id, rev: step.rev, waitMs: 20000 });
    }
  }
  return step;
}

async function main() {
  const [provider = "anthropic", kind = "subscription"] = process.argv.slice(2);
  if (provider === "models") {
    const response = await fetch("http://127.0.0.1:38886/api/v1/system/execution-options?providerId=bb-harness", {
      headers: { authorization: `Bearer bbl_${process.env.BB_ACCESS_TOKEN}` },
    });
    if (!response.ok) throw new Error(`execution-options: HTTP ${response.status}`);
    const { models } = await response.json();
    if (!models.length) console.log("Моделей нет: сначала войдите — bb-sign-in");
    for (const m of models) console.log(`${m.model}${m.isDefault ? "   (по умолчанию)" : ""}   ${m.displayName}`);
    return;
  }
  if (provider === "list") {
    for (const p of rpc("signIns.list", null).providers) {
      if (p.signIn || p.accounts.length) {
        console.log(`${p.id}: ${p.accounts.map((a) => `${a.label} (${a.kind}${a.isDefault ? ", по умолчанию" : ""})`).join(", ") || "вход выполнен"}`);
      }
    }
    return;
  }
  if (kind === "key") {
    const key = await ask(`API-ключ ${provider}: `, true);
    rpc("signIns.setKey", { provider, key });
    console.log(`Готово: ключ ${provider} сохранён в bb.`);
    return;
  }
  const step = await subscription(provider);
  if (step.status === "done") {
    console.log(`Готово: bb harness вошёл в ${provider}.`);
  } else {
    console.error(`Вход не выполнен: ${step.error || step.status}`);
    process.exitCode = 1;
  }
}

main().catch((error) => {
  console.error(String(error.stderr || error.message || error).trim());
  process.exitCode = 1;
});
