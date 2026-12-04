package com.example.urlshortener.controller;

import com.example.urlshortener.Application;
import com.example.urlshortener.model.ApiErrorResponse;
import com.example.urlshortener.service.UrlServiceException;
import jakarta.servlet.http.HttpServletRequest;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.dao.DataAccessException;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.transaction.TransactionException;
import org.springframework.web.HttpMediaTypeNotSupportedException;
import org.springframework.web.HttpRequestMethodNotSupportedException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.servlet.NoHandlerFoundException;
import org.springframework.web.servlet.resource.NoResourceFoundException;

/** Maps application and MVC failures to the shared response envelope. */
@RestControllerAdvice
public class ApiExceptionHandler {
    private static final Logger LOGGER = LoggerFactory.getLogger(ApiExceptionHandler.class);

    @ExceptionHandler(ApiProblem.class)
    public ResponseEntity<ApiErrorResponse> problem(ApiProblem problem, HttpServletRequest request) {
        return response(problem.status(), problem.code(), problem.getMessage(), request);
    }

    @ExceptionHandler(UrlServiceException.class)
    public ResponseEntity<ApiErrorResponse> serviceFailure(UrlServiceException failure, HttpServletRequest request) {
        return switch (failure.reason()) {
            case INVALID_DESTINATION -> response(HttpStatus.BAD_REQUEST, "INVALID_URL",
                    "The url field must be a valid HTTP or HTTPS URL.", request);
            case SHORT_URL_NOT_FOUND -> notFound(request);
            case CODE_ALLOCATION_EXHAUSTED -> response(HttpStatus.SERVICE_UNAVAILABLE, "CODE_SPACE_RETRY_EXHAUSTED",
                    "A short code could not be allocated.", request);
        };
    }

    @ExceptionHandler({NoHandlerFoundException.class, NoResourceFoundException.class})
    public ResponseEntity<ApiErrorResponse> notFound(HttpServletRequest request) {
        return response(HttpStatus.NOT_FOUND, "SHORT_URL_NOT_FOUND", "Short URL not found.", request);
    }

    @ExceptionHandler(HttpMediaTypeNotSupportedException.class)
    public ResponseEntity<ApiErrorResponse> unsupportedMediaType(HttpServletRequest request) {
        return response(HttpStatus.UNSUPPORTED_MEDIA_TYPE, "UNSUPPORTED_MEDIA_TYPE", "Content-Type must be application/json.", request);
    }

    @ExceptionHandler(HttpRequestMethodNotSupportedException.class)
    public ResponseEntity<ApiErrorResponse> unsupportedMethod(HttpRequestMethodNotSupportedException exception,
            HttpServletRequest request) {
        return ResponseEntity.status(HttpStatus.METHOD_NOT_ALLOWED)
                .headers(exception.getHeaders())
                .contentType(MediaType.APPLICATION_JSON)
                .body(error("METHOD_NOT_ALLOWED", "The HTTP method is not allowed for this resource.", request));
    }

    @ExceptionHandler({DataAccessException.class, TransactionException.class})
    public ResponseEntity<ApiErrorResponse> storageUnavailable(HttpServletRequest request) {
        return response(HttpStatus.SERVICE_UNAVAILABLE, "STORAGE_UNAVAILABLE", "Storage is temporarily unavailable.", request);
    }

    @ExceptionHandler(Exception.class)
    public ResponseEntity<ApiErrorResponse> unexpectedFailure(HttpServletRequest request) {
        return response(HttpStatus.INTERNAL_SERVER_ERROR, "INTERNAL_ERROR", "An unexpected error occurred.", request);
    }

    private static ResponseEntity<ApiErrorResponse> response(HttpStatus status, String code, String message,
            HttpServletRequest request) {
        ApiErrorResponse body = error(code, message, request);
        if (status.is5xxServerError()) {
            LOGGER.warn("URL shortener request failed requestId={} status={} errorCode={}",
                    body.error().requestId(), status.value(), code);
        }
        return ResponseEntity.status(status).contentType(MediaType.APPLICATION_JSON).body(body);
    }

    private static ApiErrorResponse error(String code, String message, HttpServletRequest request) {
        String requestId = (String) request.getAttribute(Application.REQUEST_ID_ATTRIBUTE);
        return new ApiErrorResponse(new ApiErrorResponse.ErrorDetail(code, message, requestId));
    }
}
