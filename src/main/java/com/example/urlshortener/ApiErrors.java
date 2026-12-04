package com.example.urlshortener;

import jakarta.servlet.http.HttpServletRequest;
import org.springframework.dao.DataAccessException;
import org.springframework.http.HttpHeaders;
import org.springframework.http.ResponseEntity;
import org.springframework.web.HttpMediaTypeNotSupportedException;
import org.springframework.web.HttpRequestMethodNotSupportedException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;
import org.springframework.web.servlet.NoHandlerFoundException;
import org.springframework.web.servlet.resource.NoResourceFoundException;

@RestControllerAdvice
class ApiErrors {
    @ExceptionHandler(ApiProblem.class)
    ResponseEntity<ApiProblem.Envelope> known(ApiProblem problem, HttpServletRequest request) {
        return ResponseEntity.status(problem.status).body(problem.envelope(request));
    }

    @ExceptionHandler(DataAccessException.class)
    ResponseEntity<ApiProblem.Envelope> storage(DataAccessException ex, HttpServletRequest request) {
        request.setAttribute(RequestLog.ERROR_CLASS, ex.getClass().getSimpleName());
        return known(new ApiProblem(503, "STORAGE_UNAVAILABLE", "Storage is temporarily unavailable"), request);
    }

    @ExceptionHandler(HttpMediaTypeNotSupportedException.class)
    ResponseEntity<ApiProblem.Envelope> unsupportedMedia(HttpServletRequest request) {
        return known(new ApiProblem(415, "UNSUPPORTED_MEDIA_TYPE", "Use application/json"), request);
    }

    @ExceptionHandler(HttpRequestMethodNotSupportedException.class)
    ResponseEntity<ApiProblem.Envelope> unsupportedMethod(
            HttpRequestMethodNotSupportedException ex, HttpServletRequest request) {
        var problem = new ApiProblem(405, "METHOD_NOT_ALLOWED", "Method not allowed");
        var allowed = ex.getHeaders().getFirst(HttpHeaders.ALLOW);
        var response = ResponseEntity.status(405);
        if (allowed != null) {
            response.header(HttpHeaders.ALLOW, allowed);
        }
        return response.body(problem.envelope(request));
    }

    @ExceptionHandler({NoHandlerFoundException.class, NoResourceFoundException.class})
    ResponseEntity<ApiProblem.Envelope> missing(HttpServletRequest request) {
        return known(ApiProblem.missing(), request);
    }

    @ExceptionHandler(Exception.class)
    ResponseEntity<ApiProblem.Envelope> unexpected(Exception ex, HttpServletRequest request) {
        request.setAttribute(RequestLog.ERROR_CLASS, ex.getClass().getSimpleName());
        return known(new ApiProblem(500, "INTERNAL_ERROR", "An internal error occurred"), request);
    }
}

final class ApiProblem extends RuntimeException {
    final int status;
    private final String code;

    ApiProblem(int status, String code, String message) {
        super(message);
        this.status = status;
        this.code = code;
    }

    static ApiProblem missing() {
        return new ApiProblem(404, "SHORT_URL_NOT_FOUND", "Short link not found");
    }

    Envelope envelope(HttpServletRequest request) {
        return new Envelope(new Detail(code, getMessage(), (String) request.getAttribute(RequestLog.REQUEST_ID)));
    }

    record Envelope(Detail error) {}
    record Detail(String code, String message, String requestId) {}
}
