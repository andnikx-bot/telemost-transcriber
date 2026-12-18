// Отмечает мастер первого запуска bb пройденным. Его шаг «Projects» ищет git-репозитории на машине,
// а у этого сервера bb машины нет (bb-server без демона), и мастер крутится бесконечно.
// Запускается из entrypoint.sh после старта сервера; повторный запуск ничего не меняет.
const base = "http://127.0.0.1:38886/api/v1";
const headers = {
  authorization: `Bearer bbl_${process.env.BB_ACCESS_TOKEN}`,
  "content-type": "application/json",
};

const configResponse = await fetch(`${base}/system/config`, { headers });
if (!configResponse.ok) throw new Error(`system/config: HTTP ${configResponse.status}`);
const general = (await configResponse.json()).generalSettings;
if (general.onboardingCompletedAt === null) {
  general.onboardingCompletedAt = new Date().toISOString();
  // PUT принимает только полный объект настроек
  const response = await fetch(`${base}/settings/general`, { method: "PUT", headers, body: JSON.stringify(general) });
  if (!response.ok) throw new Error(`settings/general: HTTP ${response.status} ${await response.text()}`);
  console.log("мастер первого запуска bb пропущен");
}
