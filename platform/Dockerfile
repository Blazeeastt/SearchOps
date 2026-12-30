FROM maven:3.9-eclipse-temurin-21 AS build
WORKDIR /src
COPY pom.xml .
RUN mvn -q -B dependency:go-offline
COPY src src
RUN mvn -q -B package

FROM eclipse-temurin:21-jre
RUN useradd --system searchops
COPY --from=build /src/target/searchops.jar /app/searchops.jar
USER searchops
# Containers get memory limits from the orchestrator, so the heap follows the limit.
ENV JAVA_TOOL_OPTIONS="-XX:MaxRAMPercentage=70"
ENTRYPOINT ["java", "-jar", "/app/searchops.jar"]
