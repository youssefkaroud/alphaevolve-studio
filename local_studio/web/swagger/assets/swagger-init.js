/* Same-origin Swagger UI bootstrap for AlphaEvolve Studio.
 * External script so the server's strict CSP (`script-src 'self'`) stays intact.
 * BaseLayout intentionally omits the top-bar URL input; queryConfigEnabled=false
 * prevents ?url= overrides, and requestInterceptor pins Try-it-out to this origin.
 */
(function () {
  "use strict";

  var container = document.getElementById("swagger-ui");
  if (typeof window.SwaggerUIBundle !== "function") {
    if (container) {
      container.textContent = "Vendored Swagger UI bundle failed to load. Read /openapi.yaml instead.";
    }
    return;
  }

  window.ui = window.SwaggerUIBundle({
    url: "/openapi.yaml",
    dom_id: "#swagger-ui",
    layout: "BaseLayout",
    presets: [window.SwaggerUIBundle.presets.apis],
    deepLinking: true,
    docExpansion: "list",
    filter: true,
    defaultModelsExpandDepth: 1,
    defaultModelExpandDepth: 1,
    displayRequestDuration: true,
    tryItOutEnabled: true,
    queryConfigEnabled: false,
    validatorUrl: null,
    oauth2RedirectUrl: undefined,
    supportedSubmitMethods: ["get", "post", "put"],
    requestInterceptor: function (request) {
      var target = new URL(request.url, window.location.origin);
      if (target.origin !== window.location.origin) {
        throw new Error("Studio Swagger UI only sends requests to its own local origin.");
      }
      request.url = target.pathname + target.search;
      delete request.headers.Authorization;
      delete request.headers["X-Api-Key"];
      request.headers["X-Studio-Swagger"] = "local";
      return request;
    }
  });
})();
