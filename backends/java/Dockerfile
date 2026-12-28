# The Java backend's image, in stages (spec/decisions/0038):
#   base     Maven and the JDK
#   build    the application, extracted from its jar in layers
#   runtime  those layers on a Java runtime, run as a non-root user: what `docker compose up` starts
#   dev      every dependency and plugin, for `docker compose run --rm java-checks`

FROM maven:3.10.3-eclipse-temurin-25 AS base
WORKDIR /app
COPY pom.xml ./
COPY .mvn .mvn

FROM base AS build
COPY src src
# Maven's repository, kept between builds, as Docker's guide to Java images does
# (docs.docker.com/guides/java/containerize/).
RUN --mount=type=cache,target=/root/.m2 mvn -q -B -ntp package -Dmaven.test.skip=true
# As Spring Boot's guide to Dockerfiles does
# (docs.spring.io/spring-boot/reference/packaging/container-images/dockerfiles.html).
RUN java -Djarmode=tools -jar target/application.jar extract --layers --destination extracted

FROM eclipse-temurin:25.0.5.1_2-jre-noble AS runtime
WORKDIR /application
# The fake's tokens, from Compose's named build context (spec/decisions/0011).
COPY --from=contract fake-tokens.json /contract/fake-tokens.json
COPY --from=build /app/extracted/dependencies/ ./
COPY --from=build /app/extracted/spring-boot-loader/ ./
COPY --from=build /app/extracted/snapshot-dependencies/ ./
COPY --from=build /app/extracted/application/ ./
# The image has no user of its own. The number is any that isn't root's.
USER 10001:10001
EXPOSE 8000
ENTRYPOINT ["java", "-jar", "application.jar"]

FROM base AS dev
# The contract, from Compose's named build context (spec/decisions/0011). The checks also mount
# it read-only at the same place, so they see the current file.
COPY --from=contract . /contract/
COPY src src
# Everything the checks need, into the image, so they run without the network.
RUN mvn -q -B -ntp verify
