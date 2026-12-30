package io.searchops;

import io.searchops.catalog.CatalogService;
import io.searchops.indexer.IndexerService;
import io.searchops.search.SearchService;

/** One jar, three services. The first argument picks which one this process runs. */
public final class Main {
    public static void main(String[] args) throws Exception {
        String service = args.length > 0 ? args[0] : "";
        switch (service) {
            case "catalog" -> CatalogService.start();
            case "indexer" -> IndexerService.start();
            case "search" -> SearchService.start();
            default -> {
                System.err.println("usage: java -jar searchops.jar catalog|indexer|search");
                System.exit(2);
            }
        }
    }
}
