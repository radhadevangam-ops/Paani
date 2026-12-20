const $ = (id) => document.getElementById(id);
async function request(url, method = "GET", body) {
  const headers = { "Content-Type": "application/json" };
  if (url.startsWith("/admin/") || method !== "GET") headers["X-Admin-Key"] = $("key").value;
  const r = await fetch(url, { method, headers, body: JSON.stringify(body), cache: "no-store" });
  const d = await r.json();
  if (!r.ok) throw Error(typeof d.detail === "string" ? d.detail : "Check your input.");
  return d;
}
const show = (e) => ($("msg").textContent = e.message);
async function places() {
  const data = await request("/localities");
  $("location").replaceChildren(...data.map((x) => new Option(x.name, x.id)));
  $("rows").replaceChildren();
}
async function review() {
  const id = $("location").value;
  if (!id) throw Error("Add a locality first.");
  const path = "/admin/" + id + "/reports";
  $("rows").replaceChildren();
  const data = await request(path);
  if ($("location").value !== id) return;
  $("msg").textContent = data.length + " resident reports";
  for (const item of data) {
    const row = $("rows").insertRow();
    row.insertCell().textContent = new Date(item.actual_arrival).toLocaleString("en-IN", {
      timeZone: "Asia/Kolkata",
    });
    row.insertCell().textContent = item.duration_minutes ?? "—";
    const button = document.createElement("button");
    button.textContent = item.excluded ? "Restore" : "Exclude";
    row.insertCell().append(button);
    button.onclick = async () => {
      button.disabled = true;
      try {
        await request(path + "/" + item.id, "PATCH", { excluded: !item.excluded });
        await review();
      } catch (e) {
        button.disabled = false;
        show(e);
      }
    };
  }
}
$("create").onsubmit = async (event) => {
  event.preventDefault();
  try {
    const place = await request("/localities", "POST", { name: $("name").value });
    await places();
    $("location").value = place.id;
    $("name").value = "";
    $("msg").textContent = "Added " + place.name;
  } catch (e) {
    show(e);
  }
};
$("rename").onclick = async () => {
  const id = $("location").value;
  if (!id || !$("name").value.trim()) {
    show(Error("Choose a locality and enter its new name."));
    return;
  }
  try {
    const place = await request("/admin/" + id + "/locality", "PATCH", { name: $("name").value });
    await places();
    $("location").value = place.id;
    $("name").value = "";
    $("msg").textContent = "Renamed locality to " + place.name;
  } catch (e) {
    show(e);
  }
};
$("location").onchange = () => {
  $("rows").replaceChildren();
  $("msg").textContent = "";
};
$("load").onclick = () => review().catch(show);
places().catch(show);
