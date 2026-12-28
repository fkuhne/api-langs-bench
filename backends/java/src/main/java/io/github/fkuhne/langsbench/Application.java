package io.github.fkuhne.langsbench;

import java.nio.file.Path;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.boot.jackson.autoconfigure.JsonMapperBuilderCustomizer;
import org.springframework.context.annotation.Bean;
import tools.jackson.databind.cfg.CoercionAction;
import tools.jackson.databind.cfg.CoercionInputShape;
import tools.jackson.databind.cfg.EnumFeature;
import tools.jackson.databind.json.JsonMapper;
import tools.jackson.databind.type.LogicalType;

/** The backend's start-up: its settings, its JSON and the model's client they name. */
@SpringBootApplication
@EnableConfigurationProperties({LlmSettings.class, FakeSettings.class})
public class Application {
  /** Where every image and every gate finds the contract's tokens (spec/decisions/0011). */
  static final Path TOKENS_FILE = Path.of("/contract/fake-tokens.json");

  /**
   * Serves until it's told to stop. With the argument `healthcheck`, it asks a running backend
   * whether it's ready instead.
   */
  public static void main(String[] arguments) {
    if (arguments.length > 0 && arguments[0].equals("healthcheck")) {
      System.exit(Healthcheck.isReady("http://127.0.0.1:8000") ? 0 : 1);
    }
    SpringApplication.run(Application.class, arguments);
  }

  /** JSON as the contract reads it: no number is taken for a text or a role. */
  @Bean
  JsonMapperBuilderCustomizer strictJson() {
    return builder ->
        builder
            .enable(EnumFeature.FAIL_ON_NUMBERS_FOR_ENUMS)
            .withCoercionConfig(
                LogicalType.Textual,
                config ->
                    config
                        .setCoercion(CoercionInputShape.Integer, CoercionAction.Fail)
                        .setCoercion(CoercionInputShape.Float, CoercionAction.Fail)
                        .setCoercion(CoercionInputShape.Boolean, CoercionAction.Fail));
  }

  /** The client the settings name: the upstream's, or the in-process fake. Spring closes it. */
  @Bean
  Llm llm(LlmSettings settings, FakeSettings fake, JsonMapper json) {
    return switch (settings.provider()) {
      case FAKE -> new FakeLlm(fake, FakeLlm.loadTokens(TOKENS_FILE, json));
      case OPENAI_COMPATIBLE -> new UpstreamLlm(settings, json);
    };
  }
}
