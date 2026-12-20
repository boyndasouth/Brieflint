/* eslint-disable no-undef */

const devCerts = require("office-addin-dev-certs");
const CopyWebpackPlugin = require("copy-webpack-plugin");
const HtmlWebpackPlugin = require("html-webpack-plugin");
const webpack = require("webpack");

const urlDev = "https://localhost:3000/";
// Production builds point the manifest at the origin they're deployed to (D43): the Pages site, or
// a PR preview's alias. Unset (e.g. CI's plain build), the manifest keeps the dev URLs.
const publicOrigin = (process.env.BRIEFLINT_PUBLIC_ORIGIN || "").replace(/\/+$/, "");
const urlProd = publicOrigin ? `${publicOrigin}/` : urlDev;
// A preview manifest gets its own add-in id and name, so it can be sideloaded next to production.
const preview = process.env.BRIEFLINT_PREVIEW === "1";
const PROD_ID = "b0d09319-9c8c-4f74-9724-34034d59014f";
const PREVIEW_ID = "5f0f7b52-6a3c-4b8e-9d0e-2c1b7a4e8f31";

function productionManifest(content) {
  let out = content.toString().replace(new RegExp(urlDev, "g"), urlProd);
  if (preview) {
    out = out
      .replace(`<Id>${PROD_ID}</Id>`, `<Id>${PREVIEW_ID}</Id>`)
      .replace('<DisplayName DefaultValue="Brieflint"/>', '<DisplayName DefaultValue="Brieflint (preview)"/>');
  }
  return out;
}

// The pane calls the API on its own origin (/api/v1/...). In dev, the dev server proxies /api to
// the local backend, so there is no mixed content (https pane -> http API) and no CORS in Word
// desktop or Word on the web. Production sets BRIEFLINT_API_BASE to the Space URL at build (M6).
const apiTarget = process.env.BRIEFLINT_API_TARGET || "http://localhost:8000";
const apiBase = process.env.BRIEFLINT_API_BASE || "/api/v1";
// How long the pane waits for /health on open (Spaces cold starts can take longer than 60 s).
const wakeTimeoutMs = Number(process.env.BRIEFLINT_WAKE_TIMEOUT_MS || 120000);

async function getHttpsOptions() {
  const httpsOptions = await devCerts.getHttpsServerOptions();
  return { ca: httpsOptions.ca, key: httpsOptions.key, cert: httpsOptions.cert };
}

module.exports = async (env, options) => {
  const dev = options.mode === "development";
  const config = {
    devtool: "source-map",
    entry: {
      polyfill: ["core-js/stable", "regenerator-runtime/runtime"],
      react: ["react", "react-dom"],
      taskpane: {
        import: ["./src/taskpane/index.tsx", "./src/taskpane/taskpane.html"],
        dependOn: "react",
      },
      commands: "./src/commands/commands.ts",
      // The web playground (D42): same components, no Office. Served as the site's index page.
      playground: {
        import: ["./src/playground/index.tsx", "./src/playground/playground.html"],
        dependOn: "react",
      },
    },
    output: {
      clean: true,
    },
    resolve: {
      extensions: [".ts", ".tsx", ".html", ".js"],
    },
    module: {
      rules: [
        {
          test: /\.ts$/,
          exclude: /node_modules/,
          use: {
            loader: "babel-loader",
          },
        },
        {
          test: /\.tsx?$/,
          exclude: /node_modules/,
          use: ["ts-loader"],
        },
        {
          test: /\.html$/,
          exclude: /node_modules/,
          use: "html-loader",
        },
        {
          test: /\.(png|jpg|jpeg|ttf|woff|woff2|gif|ico)$/,
          type: "asset/resource",
          generator: {
            filename: "assets/[name][ext][query]",
          },
        },
      ],
    },
    plugins: [
      new HtmlWebpackPlugin({
        filename: "taskpane.html",
        template: "./src/taskpane/taskpane.html",
        chunks: ["polyfill", "taskpane", "react"],
      }),
      new CopyWebpackPlugin({
        patterns: [
          {
            from: "assets/*",
            to: "assets/[name][ext][query]",
          },
          {
            from: "manifest*.xml",
            to: "[name]" + "[ext]",
            transform(content) {
              if (dev) {
                return content;
              } else {
                return productionManifest(content);
              }
            },
          },
        ],
      }),
      new HtmlWebpackPlugin({
        filename: "commands.html",
        template: "./src/commands/commands.html",
        chunks: ["polyfill", "commands"],
      }),
      new HtmlWebpackPlugin({
        filename: "index.html",
        template: "./src/playground/playground.html",
        chunks: ["polyfill", "playground", "react"],
      }),
      new webpack.ProvidePlugin({
        Promise: ["es6-promise", "Promise"],
      }),
      new webpack.DefinePlugin({
        __BRIEFLINT_API_BASE__: JSON.stringify(apiBase),
        __BRIEFLINT_WAKE_TIMEOUT_MS__: JSON.stringify(wakeTimeoutMs),
      }),
    ],
    devServer: {
      hot: true,
      // Compression buffers the SSE stream (D38) behind the /api proxy; results must arrive live.
      compress: false,
      headers: {
        "Access-Control-Allow-Origin": "*",
      },
      server: {
        type: "https",
        options: env.WEBPACK_BUILD || options.https !== undefined ? options.https : await getHttpsOptions(),
      },
      port: process.env.npm_package_config_dev_server_port || 3000,
      proxy: [
        {
          context: ["/api"],
          target: apiTarget,
          pathRewrite: { "^/api": "" },
        },
      ],
    },
  };

  return config;
};
