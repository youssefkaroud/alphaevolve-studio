package org.alphaevolve.studio.scores.web;

import com.fasterxml.jackson.core.exc.StreamReadException;
import com.fasterxml.jackson.databind.JsonMappingException;
import com.fasterxml.jackson.databind.exc.InvalidFormatException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import jakarta.validation.ConstraintViolationException;
import java.util.Arrays;
import java.util.Map;
import org.alphaevolve.studio.scores.domain.LedgerException;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.core.convert.ConversionFailedException;
import org.springframework.dao.DataAccessException;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.validation.FieldError;
import org.springframework.validation.ObjectError;
import org.springframework.web.ErrorResponseException;
import org.springframework.web.HttpMediaTypeNotSupportedException;
import org.springframework.web.HttpRequestMethodNotSupportedException;
import org.springframework.web.bind.MethodArgumentNotValidException;
import org.springframework.web.bind.MissingServletRequestParameterException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.method.annotation.MethodArgumentTypeMismatchException;
import org.springframework.web.multipart.MaxUploadSizeExceededException;
import org.springframework.web.servlet.resource.NoResourceFoundException;

/** Maps failures to {error, code} without echoing rejected input values, SQL, secrets, or stack traces. */
@RestControllerAdvice
public class ApiExceptionHandler {
  private static final Logger log = LoggerFactory.getLogger(ApiExceptionHandler.class);

  @ExceptionHandler(LedgerException.class)
  public ResponseEntity<Map<String, Object>> ledger(LedgerException exception) {
    return ResponseEntity.status(exception.status())
        .body(ApiErrorWriter.body(exception.code(), exception.getMessage()));
  }

  @ExceptionHandler(MethodArgumentNotValidException.class)
  public ResponseEntity<Map<String, Object>> beanValidation(MethodArgumentNotValidException exception) {
    // Cross-field @AssertTrue methods are domain invariants (422); malformed/missing fields are 400.
    // On records Hibernate Validator reports getter @AssertTrue as FieldError(code="AssertTrue"),
    // so check both global errors and constraint code rather than only getGlobalErrors().
    for (ObjectError error : exception.getBindingResult().getAllErrors()) {
      if (!(error instanceof FieldError) || "AssertTrue".equals(error.getCode())) {
        return ResponseEntity.unprocessableEntity()
            .body(ApiErrorWriter.body("domain_invariant_violation", safeMessage(error)));
      }
    }
    FieldError field = exception.getBindingResult().getFieldError();
    String message = field == null ? "Request validation failed." : field.getField() + ": " + safeMessage(field);
    return ResponseEntity.badRequest().body(ApiErrorWriter.body("invalid_request", message));
  }

  @ExceptionHandler(ConstraintViolationException.class)
  public ResponseEntity<Map<String, Object>> constraint(ConstraintViolationException exception) {
    String message = exception.getConstraintViolations().stream()
        .findFirst()
        .map(violation -> violation.getPropertyPath() + ": " + violation.getMessage())
        .orElse("Request constraint failed.");
    return ResponseEntity.badRequest().body(ApiErrorWriter.body("invalid_request", message));
  }

  @ExceptionHandler(HttpMessageNotReadableException.class)
  public ResponseEntity<Map<String, Object>> unreadable(HttpMessageNotReadableException exception) {
    if (RequestBoundaryFilter.hasBodyLimitCause(exception)) {
      return ResponseEntity.status(HttpStatus.PAYLOAD_TOO_LARGE)
          .body(ApiErrorWriter.body("payload_too_large", "Request body exceeds the configured byte limit."));
    }
    Throwable cause = rootMeaningfulCause(exception);
    if (cause instanceof StreamReadException) {
      String detail = cause.getMessage() == null ? "" : cause.getMessage();
      if (detail.contains("Document nesting depth") || detail.contains("String value length")
          || detail.contains("Name length") || detail.contains("Document length")
          || detail.contains("Number value length")) {
        return ResponseEntity.status(HttpStatus.PAYLOAD_TOO_LARGE)
            .body(ApiErrorWriter.body("payload_too_large", "JSON document exceeds parser depth or token limits."));
      }
    }
    String message = "Malformed JSON body.";
    if (cause instanceof InvalidFormatException invalid && invalid.getTargetType() != null
        && invalid.getTargetType().isEnum() && !invalid.getPath().isEmpty()) {
      String field = invalid.getPath().get(invalid.getPath().size() - 1).getFieldName();
      String allowed = String.join(", ",
          Arrays.stream(invalid.getTargetType().getEnumConstants()).map(Object::toString).toList());
      message = "Invalid value for " + field + "; expected one of: " + allowed + ".";
    } else if (cause instanceof JsonMappingException mapping && !mapping.getPath().isEmpty()) {
      message = "Invalid value for field: " + mapping.getPath().get(mapping.getPath().size() - 1).getFieldName() + ".";
    } else if (exception.getMessage() != null && exception.getMessage().contains("Required request body is missing")) {
      message = "A JSON request body is required.";
    }
    return ResponseEntity.badRequest().body(ApiErrorWriter.body("invalid_request", message));
  }

  @ExceptionHandler(MethodArgumentTypeMismatchException.class)
  public ResponseEntity<Map<String, Object>> mismatch(MethodArgumentTypeMismatchException exception) {
    String message = "Query parameter " + exception.getName() + " has an invalid value.";
    if (exception.getRequiredType() != null && exception.getRequiredType().isEnum()) {
      String allowed = String.join(", ",
          Arrays.stream(exception.getRequiredType().getEnumConstants()).map(Object::toString).toList());
      message = "Query parameter " + exception.getName() + " must be one of: " + allowed + ".";
    }
    return ResponseEntity.badRequest().body(ApiErrorWriter.body("invalid_request", message));
  }

  @ExceptionHandler({MissingServletRequestParameterException.class, ConversionFailedException.class})
  public ResponseEntity<Map<String, Object>> badParameter(Exception exception) {
    return ResponseEntity.badRequest()
        .body(ApiErrorWriter.body("invalid_request", "Missing or invalid request parameter."));
  }

  @ExceptionHandler(HttpRequestMethodNotSupportedException.class)
  public ResponseEntity<Map<String, Object>> methodNotAllowed(HttpRequestMethodNotSupportedException exception) {
    HttpHeaders headers = new HttpHeaders();
    if (exception.getSupportedHttpMethods() != null) {
      headers.setAllow(exception.getSupportedHttpMethods());
    }
    return new ResponseEntity<>(
        ApiErrorWriter.body("method_not_allowed", "HTTP method is not supported for this route."),
        headers, HttpStatus.METHOD_NOT_ALLOWED);
  }

  @ExceptionHandler(HttpMediaTypeNotSupportedException.class)
  public ResponseEntity<Map<String, Object>> unsupportedMedia(HttpMediaTypeNotSupportedException exception) {
    return ResponseEntity.status(HttpStatus.UNSUPPORTED_MEDIA_TYPE)
        .body(ApiErrorWriter.body("unsupported_media_type", "Content-Type must be application/json."));
  }

  @ExceptionHandler(MaxUploadSizeExceededException.class)
  public ResponseEntity<Map<String, Object>> uploadTooLarge(MaxUploadSizeExceededException exception) {
    return ResponseEntity.status(HttpStatus.PAYLOAD_TOO_LARGE)
        .body(ApiErrorWriter.body("payload_too_large", "Request body exceeds the configured byte limit."));
  }

  @ExceptionHandler(NoResourceFoundException.class)
  public ResponseEntity<Map<String, Object>> notFound(NoResourceFoundException exception) {
    return ResponseEntity.status(HttpStatus.NOT_FOUND)
        .body(ApiErrorWriter.body("not_found", "The requested route was not found."));
  }

  @ExceptionHandler(DataAccessException.class)
  public ResponseEntity<Map<String, Object>> database(DataAccessException exception) {
    log.error("Database failure in score service: {}", exception.getClass().getSimpleName(), exception);
    return ResponseEntity.status(HttpStatus.INTERNAL_SERVER_ERROR)
        .body(ApiErrorWriter.body("internal_error", "A persistence error occurred while serving the request."));
  }

  @ExceptionHandler(ErrorResponseException.class)
  public ResponseEntity<Map<String, Object>> springError(ErrorResponseException exception) {
    int status = exception.getStatusCode().value();
    String code = switch (status) {
      case 404 -> "not_found";
      case 405 -> "method_not_allowed";
      case 413 -> "payload_too_large";
      case 415 -> "unsupported_media_type";
      default -> status >= 500 ? "internal_error" : "invalid_request";
    };
    String message = status >= 500 ? "The service could not complete the request." : "Request could not be processed.";
    return ResponseEntity.status(status).body(ApiErrorWriter.body(code, message));
  }

  @ExceptionHandler(Exception.class)
  public Object unexpected(
      Exception exception, HttpServletRequest request, HttpServletResponse response) throws Exception {
    if (RequestBoundaryFilter.hasBodyLimitCause(exception)) {
      return ResponseEntity.status(HttpStatus.PAYLOAD_TOO_LARGE)
          .body(ApiErrorWriter.body("payload_too_large", "Request body exceeds the configured byte limit."));
    }
    // Static resources and non-API docs should keep their normal container handling.
    String path = request.getRequestURI();
    if (!path.startsWith("/api/")) throw exception;
    log.error("Unhandled API failure ({}): {}", path, exception.getClass().getSimpleName(), exception);
    return ResponseEntity.status(HttpStatus.INTERNAL_SERVER_ERROR)
        .body(ApiErrorWriter.body("internal_error", "An unexpected internal error occurred."));
  }

  private static String safeMessage(ObjectError error) {
    String message = error.getDefaultMessage();
    return message == null || message.isBlank() ? "Invalid value." : message;
  }

  private static Throwable rootMeaningfulCause(Throwable throwable) {
    Throwable current = throwable;
    while (current.getCause() != null && current.getCause() != current) {
      current = current.getCause();
      if (current instanceof InvalidFormatException || current instanceof JsonMappingException
          || current instanceof StreamReadException) {
        return current;
      }
    }
    return throwable.getCause() == null ? throwable : current;
  }
}
