package org.alphaevolve.studio.local;

import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** Small strict JSON codec for the dependency-free local REST service. */
final class JsonCodec {
  private JsonCodec() {}

  static Object parse(String input) {
    Parser parser = new Parser(input);
    Object value = parser.readValue(0);
    parser.skipWhitespace();
    if (!parser.atEnd()) {
      throw new IllegalArgumentException("Unexpected trailing JSON content.");
    }
    return value;
  }

  static String stringify(Object value) {
    StringBuilder output = new StringBuilder();
    writeValue(output, value);
    return output.toString();
  }

  private static void writeValue(StringBuilder output, Object value) {
    if (value == null) {
      output.append("null");
    } else if (value instanceof String) {
      writeString(output, (String) value);
    } else if (value instanceof Boolean || value instanceof Integer || value instanceof Long
        || value instanceof BigDecimal) {
      output.append(value.toString());
    } else if (value instanceof Number) {
      double number = ((Number) value).doubleValue();
      if (!Double.isFinite(number)) {
        throw new IllegalArgumentException("JSON numbers must be finite.");
      }
      output.append(value.toString());
    } else if (value instanceof Map<?, ?>) {
      output.append('{');
      boolean first = true;
      for (Map.Entry<?, ?> entry : ((Map<?, ?>) value).entrySet()) {
        if (!(entry.getKey() instanceof String)) {
          throw new IllegalArgumentException("JSON object keys must be strings.");
        }
        if (!first) {
          output.append(',');
        }
        first = false;
        writeString(output, (String) entry.getKey());
        output.append(':');
        writeValue(output, entry.getValue());
      }
      output.append('}');
    } else if (value instanceof Iterable<?>) {
      output.append('[');
      boolean first = true;
      for (Object item : (Iterable<?>) value) {
        if (!first) {
          output.append(',');
        }
        first = false;
        writeValue(output, item);
      }
      output.append(']');
    } else {
      writeString(output, value.toString());
    }
  }

  private static void writeString(StringBuilder output, String value) {
    output.append('"');
    for (int index = 0; index < value.length(); index++) {
      char ch = value.charAt(index);
      switch (ch) {
        case '"': output.append("\\\""); break;
        case '\\': output.append("\\\\"); break;
        case '\b': output.append("\\b"); break;
        case '\f': output.append("\\f"); break;
        case '\n': output.append("\\n"); break;
        case '\r': output.append("\\r"); break;
        case '\t': output.append("\\t"); break;
        default:
          if (ch < 0x20 || ch == '\u2028' || ch == '\u2029') {
            output.append(String.format("\\u%04x", (int) ch));
          } else {
            output.append(ch);
          }
      }
    }
    output.append('"');
  }

  private static final class Parser {
    private final String input;
    private int index;

    Parser(String input) {
      this.input = input;
    }

    boolean atEnd() {
      return index >= input.length();
    }

    void skipWhitespace() {
      while (!atEnd()) {
        char ch = input.charAt(index);
        if (ch == ' ' || ch == '\n' || ch == '\r' || ch == '\t') {
          index++;
        } else {
          break;
        }
      }
    }

    Object readValue(int depth) {
      if (depth > 32) {
        throw new IllegalArgumentException("JSON nesting exceeds the limit.");
      }
      skipWhitespace();
      if (atEnd()) {
        throw new IllegalArgumentException("JSON input is empty or incomplete.");
      }
      char ch = input.charAt(index);
      if (ch == '{') return readObject(depth + 1);
      if (ch == '[') return readArray(depth + 1);
      if (ch == '"') return readString();
      if (ch == 't') return readLiteral("true", Boolean.TRUE);
      if (ch == 'f') return readLiteral("false", Boolean.FALSE);
      if (ch == 'n') return readLiteral("null", null);
      if (ch == '-' || (ch >= '0' && ch <= '9')) return readNumber();
      throw new IllegalArgumentException("Invalid JSON value.");
    }

    private Map<String, Object> readObject(int depth) {
      index++;
      skipWhitespace();
      Map<String, Object> result = new LinkedHashMap<>();
      if (consume('}')) return result;
      while (true) {
        skipWhitespace();
        if (atEnd() || input.charAt(index) != '"') {
          throw new IllegalArgumentException("JSON object keys must be quoted strings.");
        }
        String key = readString();
        if (result.containsKey(key)) {
          throw new IllegalArgumentException("Duplicate JSON object key.");
        }
        skipWhitespace();
        require(':');
        Object value = readValue(depth);
        result.put(key, value);
        skipWhitespace();
        if (consume('}')) return result;
        require(',');
      }
    }

    private List<Object> readArray(int depth) {
      index++;
      skipWhitespace();
      List<Object> result = new ArrayList<>();
      if (consume(']')) return result;
      while (true) {
        result.add(readValue(depth));
        skipWhitespace();
        if (consume(']')) return result;
        require(',');
      }
    }

    private String readString() {
      require('"');
      StringBuilder result = new StringBuilder();
      while (!atEnd()) {
        char ch = input.charAt(index++);
        if (ch == '"') return result.toString();
        if (ch < 0x20) {
          throw new IllegalArgumentException("Unescaped control character in JSON string.");
        }
        if (ch != '\\') {
          result.append(ch);
          continue;
        }
        if (atEnd()) throw new IllegalArgumentException("Incomplete JSON string escape.");
        char escaped = input.charAt(index++);
        switch (escaped) {
          case '"': result.append('"'); break;
          case '\\': result.append('\\'); break;
          case '/': result.append('/'); break;
          case 'b': result.append('\b'); break;
          case 'f': result.append('\f'); break;
          case 'n': result.append('\n'); break;
          case 'r': result.append('\r'); break;
          case 't': result.append('\t'); break;
          case 'u': result.append(readUnicodeEscape()); break;
          default: throw new IllegalArgumentException("Invalid JSON string escape.");
        }
      }
      throw new IllegalArgumentException("Unterminated JSON string.");
    }

    private char readUnicodeEscape() {
      if (index + 4 > input.length()) {
        throw new IllegalArgumentException("Incomplete Unicode escape.");
      }
      int value = 0;
      for (int count = 0; count < 4; count++) {
        int digit = Character.digit(input.charAt(index++), 16);
        if (digit < 0) throw new IllegalArgumentException("Invalid Unicode escape.");
        value = (value << 4) | digit;
      }
      return (char) value;
    }

    private Object readLiteral(String expected, Object value) {
      if (!input.startsWith(expected, index)) {
        throw new IllegalArgumentException("Invalid JSON literal.");
      }
      index += expected.length();
      return value;
    }

    private BigDecimal readNumber() {
      int start = index;
      if (consume('-') && atEnd()) throw new IllegalArgumentException("Incomplete JSON number.");
      if (consume('0')) {
        if (!atEnd() && Character.isDigit(input.charAt(index))) {
          throw new IllegalArgumentException("Leading zero in JSON number.");
        }
      } else {
        requireDigitOneToNine();
        while (!atEnd() && Character.isDigit(input.charAt(index))) index++;
      }
      if (consume('.')) {
        if (atEnd() || !Character.isDigit(input.charAt(index))) {
          throw new IllegalArgumentException("Invalid JSON fraction.");
        }
        while (!atEnd() && Character.isDigit(input.charAt(index))) index++;
      }
      if (consume('e') || consume('E')) {
        if (!consume('+')) consume('-');
        if (atEnd() || !Character.isDigit(input.charAt(index))) {
          throw new IllegalArgumentException("Invalid JSON exponent.");
        }
        while (!atEnd() && Character.isDigit(input.charAt(index))) index++;
      }
      try {
        return new BigDecimal(input.substring(start, index));
      } catch (NumberFormatException exception) {
        throw new IllegalArgumentException("Invalid JSON number.");
      }
    }

    private void requireDigitOneToNine() {
      if (atEnd() || input.charAt(index) < '1' || input.charAt(index) > '9') {
        throw new IllegalArgumentException("Invalid JSON number.");
      }
      index++;
    }

    private boolean consume(char expected) {
      if (!atEnd() && input.charAt(index) == expected) {
        index++;
        return true;
      }
      return false;
    }

    private void require(char expected) {
      if (!consume(expected)) {
        throw new IllegalArgumentException("Malformed JSON structure.");
      }
    }
  }
}
