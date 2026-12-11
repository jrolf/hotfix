(function () {
  const tableBody = document.getElementById("bench-tbody");
  const modelSelect = document.getElementById("model-filter");
  const sortSelect = document.getElementById("sort-by");
  const gateForm = document.getElementById("dataset-gate-form");
  const gateMsg = document.getElementById("dataset-gate-msg");

  if (gateForm && gateMsg) {
    gateForm.addEventListener("submit", function (e) {
      e.preventDefault();
      const emailInput = gateForm.querySelector("input[type='email']");
      const email = emailInput ? emailInput.value.trim() : "";
      if (!email) return;
      gateMsg.textContent = "Request recorded for " + email + ". Full trial logs and rubric traces are on GitHub (jrolf/sage-bench).";
      gateMsg.style.display = "block";
      gateForm.reset();
    });
  }

  if (!tableBody) return;

  let allCells = [];

  function render() {
    const model = modelSelect ? modelSelect.value : "all";
    const sortBy = sortSelect ? sortSelect.value : "pass";

    let rows = allCells.slice();
    if (model !== "all") {
      rows = rows.filter(function (c) { return c.model === model; });
    } else {
      const byHarness = {};
      rows.forEach(function (c) {
        if (!byHarness[c.harness]) {
          byHarness[c.harness] = {
            harness: c.harness,
            model: "5-model aggregate",
            pass: 0,
            wall_s: 0,
            cost_usd: 0,
            count: 0,
            doc_pass: 0
          };
        }
        byHarness[c.harness].pass += c.pass;
        byHarness[c.harness].wall_s += c.wall_s;
        byHarness[c.harness].cost_usd += c.cost_usd;
        byHarness[c.harness].doc_pass += c.doc_pass;
        byHarness[c.harness].count += 1;
      });
      rows = Object.values(byHarness).filter(function (r) { return r.count === 5; });
    }

    rows.sort(function (a, b) {
      if (sortBy === "speed") return a.wall_s - b.wall_s;
      if (sortBy === "cost") return a.cost_usd - b.cost_usd;
      return b.pass - a.pass;
    });

    tableBody.innerHTML = rows.map(function (r) {
      const isHotfix = r.harness.indexOf("hfx") === 0;
      const hours = (r.wall_s / 3600).toFixed(2) + "h";
      const cost = "$" + r.cost_usd.toFixed(2);
      const totalTasks = r.count ? r.count * 50 : 50;
      const passRate = ((r.pass / totalTasks) * 100).toFixed(1) + "%";
      const cpp = r.pass > 0 ? "$" + (r.cost_usd / r.pass).toFixed(3) : "-";
      // data-label feeds the phone layout in styles.css (.table-cards), where
      // the header row is hidden and each cell shows its own column name.
      return (
        "<tr class='" + (isHotfix ? "hl" : "") + "'>" +
        "<td data-label='Harness'><code>" + r.harness + "</code></td>" +
        "<td data-label='Slice'>" + r.model + "</td>" +
        "<td data-label='Strict pass'>" + r.pass + " / " + totalTasks + " (" + passRate + ")</td>" +
        "<td data-label='Wall time'>" + hours + "</td>" +
        "<td data-label='API spend'>" + cost + "</td>" +
        "<td data-label='Cost / pass'>" + cpp + "</td>" +
        "</tr>"
      );
    }).join("");
  }

  fetch("data/sage50_v1_matrix.json")
    .then(function (res) { return res.json(); })
    .then(function (data) {
      allCells = data.cells || [];
      render();
    })
    .catch(function () {
      tableBody.innerHTML = "<tr><td colspan='6'>Unable to load data/sage50_v1_matrix.json</td></tr>";
    });

  if (modelSelect) modelSelect.addEventListener("change", render);
  if (sortSelect) sortSelect.addEventListener("change", render);
})();
