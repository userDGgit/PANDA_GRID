const runtime = "https://cdn.jsdelivr.net/npm/@stlite/browser@1.12.3/build/stlite.js";

const app = document.getElementById("app");
const startup = document.getElementById("startup");
const message = document.getElementById("startup-message");

try {
  const { mount } = await import(runtime);
  const { _kernel } = mount({
    entrypoint: "app.py",
    archives: [{
      url: "./gridscope.zip",
      format: "zip",
      options: { extractDir: "/home/pyodide" },
    }],
    prebuiltPackageNames: ["numpy", "pandas", "scipy", "pydantic", "pyarrow", "requests", "setuptools"],
    installs: [{
      // Pyodide supplies the numerical stack. DeepDiff 8 supplies the pure-Python API pandapower uses.
      requirements: [
        "pandapower==3.5.6", "plotly==6.8.0", "deepdiff==8.6.1", "pandera==0.36.0",
        "orderly-set==5.5.0", "colorama==0.4.6", "geojson==3.3.0", "typeguard==4.5.2",
        "typing-inspect==0.9.0", "mypy-extensions==1.1.0", "typing-extensions>=4.15,<5",
        "toml==0.10.2", "packaging>=26,<27", "narwhals>=1.15.1,<3", "networkx==3.6.1", "tqdm==4.70.1",
      ],
      options: { deps: false },
    }],
    streamlitConfig: {
      "theme.base": "dark",
      "theme.primaryColor": "#63DEC5",
      "theme.backgroundColor": "#0B1423",
      "theme.secondaryBackgroundColor": "#131F31",
      "theme.textColor": "#E7F0FA",
      "theme.borderColor": "#293C54",
      "theme.font": "sans-serif",
      "client.toolbarMode": "minimal",
      "browser.gatherUsageStats": false,
    },
    sharedWorker: false,
    disableProgressToasts: true,
  }, app);
  await _kernel.loaded;
  startup.hidden = true;
} catch (error) {
  console.error(error);
  message.textContent = "O motor de cálculo não arrancou. Atualiza a página para tentar novamente.";
}
