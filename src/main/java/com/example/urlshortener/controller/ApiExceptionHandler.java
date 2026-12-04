package com.example.urlshortener.controller;

import com.example.urlshortener.model.ApiErrorResponse;
import com.example.urlshortener.service.UrlServiceException;
import jakarta.servlet.http.HttpServletRequest;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.CacheControl;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.HttpMediaTypeNotSupportedException;
import org.springframework.web.HttpRequestMethodNotSupportedException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.servlet.NoHandlerFoundException;
import org.springframework.web.servlet.resource.NoResourceFoundException;

/** Translates application and MVC failures into the API error contract. */
@RestControllerAdvice
class ApiExceptionHandler {
    private static final Logger LOGGER = LoggerFactory.getLogger(ApiExceptionHandler.class);

    @ExceptionHandler(ApiProblem.class)
    ResponseEntity<ApiErrorResponse> known(ApiProblem problem, HttpServletRequest request) {
        var response = ResponseEntity.status(problem.status());
        if (problem.status() == HttpStatus.GONE) {
            response.cacheControl(CacheControl.noStore());
        }
        return response.body(problem.envelope(request));
    }

    @ExceptionHandler(UrlServiceException.class)
    ResponseEntity<ApiErrorResponse> applicationFailure(UrlServiceException exception, HttpServletRequest request) {
        ApiProblem problem = switch (exception.reason()) {
            case INVALID_DESTINATION -> new ApiProblem(HttpStatus.BAD_REQUEST, "INVALID_URL",
                    "url must be an absolute HTTP or HTTPS URL of at most 2048 bytes");
            case INVALID_EXPIRATION -> ApiProblem.invalidExpiration();
            case LINK_NOT_FOUND -> ApiProblem.notFound();
            case LINK_EXPIRED -> new ApiProblem(HttpStatus.GONE, "SHORT_URL_EXPIRED", "Short link has expired");
            case CODE_ALLOCATION_EXHAUSTED -> new ApiProblem(HttpStatus.SERVICE_UNAVAILABLE,
                    "CODE_SPACE_RETRY_EXHAUSTED", "Could not allocate a short code");
            case STORAGE_UNAVAILABLE -> storageUnavailable(exception, request);
        };
        return known(problem, request);
    }

    @ExceptionHandler(HttpMediaTypeNotSupportedException.class)
    ResponseEntity<ApiErrorResponse> unsupportedMedia(HttpServletRequest request) {
        return known(new ApiProblem(HttpStatus.UNSUPPORTED_MEDIA_TYPE, "UNSUPPORTED_MEDIA_TYPE",
                "Use application/json"), request);
    }

    @ExceptionHandler(HttpRequestMethodNotSupportedException.class)
    ResponseEntity<ApiErrorResponse> unsupportedMethod(
            HttpRequestMethodNotSupportedException exception, HttpServletRequest request) {
        var problem = new ApiProblem(HttpStatus.METHOD_NOT_ALLOWED, "METHOD_NOT_ALLOWED", "Method not allowed");
        var response = ResponseEntity.status(problem.status());
        var allowed = exception.getHeaders().getFirst(HttpHeaders.ALLOW);
        if (allowed != null) {
            response.header(HttpHeaders.ALLOW, allowed);
        }
        return response.body(problem.envelope(request));
    }

    @ExceptionHandler({NoHandlerFoundException.class, NoResourceFoundException.class})
    ResponseEntity<ApiErrorResponse> missing(HttpServletRequest request) {
        return known(ApiProblem.notFound(), request);
    }

    @ExceptionHandler(Exception.class)
    ResponseEntity<ApiErrorResponse> unexpected(Exception exception, HttpServletRequest request) {
        String errorClass = exception.getClass().getSimpleName();
        RequestLoggingFilter.recordFailure(request, errorClass);
        LOGGER.atError().addKeyValue("requestId", RequestLoggingFilter.requestId(request))
                .addKeyValue("errorClass", errorClass).log("Unexpected request failure");
        return known(new ApiProblem(HttpStatus.INTERNAL_SERVER_ERROR, "INTERNAL_ERROR",
                "An internal error occurred"), request);
    }

    private static ApiProblem storageUnavailable(UrlServiceException exception, HttpServletRequest request) {
        Throwable cause = exception.getCause();
        String errorClass = cause == null ? exception.reason().name() : cause.getClass().getSimpleName();
        RequestLoggingFilter.recordFailure(request, errorClass);
        // Driver exception text can contain SQL or input values. Log only its type.
        LOGGER.atWarn().addKeyValue("requestId", RequestLoggingFilter.requestId(request))
                .addKeyValue("errorClass", errorClass).log("URL storage operation unavailable");
        return new ApiProblem(HttpStatus.SERVICE_UNAVAILABLE, "STORAGE_UNAVAILABLE",
                "Storage is temporarily unavailable");
    }
}
