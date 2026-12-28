import { defineRailway, github, preserve, project, service } from "railway/iac";

// Setup: bun install in .railway. Preview: railway config plan --environment <name>.
//
// The front end's service is managed from the habit-tracker-front-end repo.
// Postgres is not managed here: postgres() would switch the live database from
// ghcr.io/railwayapp-templates/postgres-ssl:17 to postgres:18.
export const partial = "backend";

// Each apply deletes any variable that is set in Railway but missing here, and
// removing the service from this file deletes it. preserve() keeps the value
// stored in Railway.
export default defineRailway((ctx) => {
  const production = ctx.isEnvironment("production");
  const frontEnd = production
    ? "https://www.ergosphere.app"
    : "https://habit-tracker-front-end-staging.up.railway.app";

  const api = service("habit-tracker", {
    source: github("kugelblitz104/habit-tracker", {
      branch: production ? "main" : "staging",
      checkSuites: false,
    }),
    // Railway builds the Dockerfile at the repo root whatever the builder says.
    build: { buildEnvironment: "V3", builder: "RAILPACK" },
    healthcheck: "/health",
    healthcheckTimeout: 300,
    replicas: { "us-east4-eqdc4a": 1 },
    deploy: { restartPolicyMaxRetries: 3 },
    domains: production ? ["api.checkbox.top"] : [],
    env: {
      ACCESS_TOKEN_EXPIRY_MINUTES: "30",
      ALGORITHM: "HS256",
      CLIENT_IP_HEADER: "X-Real-IP",
      CORS_ORIGINS: production ? `https://checkbox.up.railway.app,${frontEnd}` : frontEnd,
      DATABASE_URL: preserve(),
      // Production only: without a key the API logs emails instead of sending them.
      ...(production && {
        EMAIL_FROM: "Habit Tracker <noreply@ergosphere.app>",
        RESEND_API_KEY: preserve(),
      }),
      HOST: "0.0.0.0",
      REFRESH_TOKEN_EXPIRY_DAYS: "7",
      REGISTRATION_ENABLED: "false",
      RESET_URL_BASE: `${frontEnd}/reset-password`,
      SECRET_KEY: preserve(),
      SQLALCHEMY_ECHO: "false",
    },
  });

  return project("Checkbox.top", { resources: [api] });
});
