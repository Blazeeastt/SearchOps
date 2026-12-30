package io.searchops.core;

import io.javalin.config.JavalinConfig;
import java.util.Map;

/** Routes that every service shares. */
public final class Http {
    private Http() {}

    public static void common(JavalinConfig config, Stats stats) {
        config.startup.showJavalinBanner = false;
        config.routes.get("/health", ctx -> ctx.json(Map.of("status", "ok")));
        config.routes.get("/stats", ctx -> ctx.contentType("application/json").result(stats.toJson().toString()));
        config.routes.before("/admin/*", ctx -> {
            String token = Env.get("ADMIN_TOKEN", "dev-admin");
            if (!token.equals(ctx.header("X-Admin-Token"))) throw new io.javalin.http.UnauthorizedResponse();
        });
        config.routes.post("/admin/reset-stats", ctx -> {
            stats.reset();
            ctx.status(204);
        });
    }
}
