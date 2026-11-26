# Backend (Spring Boot, Java 21)

- Code in `src/main/java/app/`, routes under `/api`. Validate input with Bean Validation (`@Valid`).
- Tests in `src/test/java/app/*Test.java`. Use `@WebMvcTest` + `MockMvc` for HTTP behaviour; test through endpoints, not internals.
- `make check` = `mvn verify` (compile with all tests). `make dev` serves on http://localhost:8000.
- Config via `application.properties` and environment variables; no secrets in code.
