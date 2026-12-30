package io.searchops.core;

import com.zaxxer.hikari.HikariConfig;
import com.zaxxer.hikari.HikariDataSource;

public final class Database {
    private Database() {}

    public static HikariDataSource connect(String name, int poolSize) {
        HikariConfig config = new HikariConfig();
        config.setJdbcUrl(Env.jdbcUrl());
        config.setUsername(Env.dbUser());
        config.setPassword(Env.dbPassword());
        config.setPoolName(name);
        config.setMaximumPoolSize(poolSize);
        config.setMinimumIdle(1);
        config.setInitializationFailTimeout(60_000);
        return new HikariDataSource(config);
    }
}
