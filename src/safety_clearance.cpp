#include "safety_clearance.hpp"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdint>
#include <initializer_list>
#include <limits>
#include <map>
#include <stdexcept>
#include <tuple>
#include <unordered_map>
#include <unordered_set>
#include <utility>

namespace eda_fixer {

namespace {

constexpr double kMmPerMil = 0.0254;
constexpr double kGeometryEpsilon = 1e-9;
constexpr double kPi = 3.14159265358979323846;

struct Point {
    double x = 0.0;
    double y = 0.0;
};

struct Bounds {
    double min_x = 0.0;
    double min_y = 0.0;
    double max_x = 0.0;
    double max_y = 0.0;
};

enum class ShapeKind {
    Circle,
    Capsule,
    Polygon,
    CapsuleChain,
    Pour,
};

struct Shape {
    ShapeKind kind = ShapeKind::Circle;
    Point a;
    Point b;
    Point center;
    double radius = 0.0;
    std::vector<Point> polygon;
    std::vector<std::pair<Point, Point>> segments;
    std::vector<std::vector<Point>> rings;
    Bounds bounds;
    std::string quality;
};

std::string uppercase_ascii(std::string value) {
    std::transform(
        value.begin(), value.end(), value.begin(),
        [](unsigned char ch) {
            return static_cast<char>(std::toupper(ch));
        });
    return value;
}

std::string lowercase_ascii(std::string value) {
    std::transform(
        value.begin(), value.end(), value.begin(),
        [](unsigned char ch) {
            return static_cast<char>(std::tolower(ch));
        });
    return value;
}

double distance(Point a, Point b) {
    return std::hypot(a.x - b.x, a.y - b.y);
}

double cross(Point a, Point b, Point c) {
    return (b.x - a.x) * (c.y - a.y) -
           (b.y - a.y) * (c.x - a.x);
}

bool on_segment(Point a, Point b, Point p) {
    return p.x >= std::min(a.x, b.x) - kGeometryEpsilon &&
           p.x <= std::max(a.x, b.x) + kGeometryEpsilon &&
           p.y >= std::min(a.y, b.y) - kGeometryEpsilon &&
           p.y <= std::max(a.y, b.y) + kGeometryEpsilon;
}

bool segments_intersect(Point a, Point b, Point c, Point d) {
    const double ab_c = cross(a, b, c);
    const double ab_d = cross(a, b, d);
    const double cd_a = cross(c, d, a);
    const double cd_b = cross(c, d, b);
    const double eps = 1e-8;

    if (((ab_c > eps && ab_d < -eps) ||
         (ab_c < -eps && ab_d > eps)) &&
        ((cd_a > eps && cd_b < -eps) ||
         (cd_a < -eps && cd_b > eps))) {
        return true;
    }
    if (std::abs(ab_c) <= eps && on_segment(a, b, c)) return true;
    if (std::abs(ab_d) <= eps && on_segment(a, b, d)) return true;
    if (std::abs(cd_a) <= eps && on_segment(c, d, a)) return true;
    if (std::abs(cd_b) <= eps && on_segment(c, d, b)) return true;
    return false;
}

double point_segment_distance(Point p, Point a, Point b) {
    const double dx = b.x - a.x;
    const double dy = b.y - a.y;
    const double length_squared = dx * dx + dy * dy;
    if (length_squared <= kGeometryEpsilon) {
        return distance(p, a);
    }
    const double t = std::clamp(
        ((p.x - a.x) * dx + (p.y - a.y) * dy) /
            length_squared,
        0.0, 1.0);
    const Point projection{
        a.x + dx * t,
        a.y + dy * t,
    };
    return distance(p, projection);
}

double segment_segment_distance(Point a, Point b, Point c, Point d) {
    if (segments_intersect(a, b, c, d)) {
        return 0.0;
    }
    return std::min({
        point_segment_distance(a, c, d),
        point_segment_distance(b, c, d),
        point_segment_distance(c, a, b),
        point_segment_distance(d, a, b),
    });
}

double point_polygon_edge_distance(
    Point point,
    const std::vector<Point>& polygon) {
    double best = std::numeric_limits<double>::infinity();
    for (std::size_t i = 0; i < polygon.size(); ++i) {
        const Point& a = polygon[i];
        const Point& b = polygon[(i + 1) % polygon.size()];
        best = std::min(best, point_segment_distance(point, a, b));
    }
    return best;
}

bool point_in_polygon(Point point,
                      const std::vector<Point>& polygon) {
    if (polygon.size() < 3) {
        return false;
    }
    bool inside = false;
    for (std::size_t i = 0, j = polygon.size() - 1;
         i < polygon.size(); j = i++) {
        const Point& a = polygon[i];
        const Point& b = polygon[j];
        if (std::abs(cross(a, b, point)) <= 1e-8 &&
            on_segment(a, b, point)) {
            return true;
        }
        const bool crosses =
            ((a.y > point.y) != (b.y > point.y)) &&
            (point.x <
             (b.x - a.x) * (point.y - a.y) /
                     (b.y - a.y) +
                 a.x);
        if (crosses) {
            inside = !inside;
        }
    }
    return inside;
}

double segment_polygon_distance(
    Point a,
    Point b,
    const std::vector<Point>& polygon) {
    if (point_in_polygon(a, polygon) ||
        point_in_polygon(b, polygon)) {
        return 0.0;
    }
    double best = std::numeric_limits<double>::infinity();
    for (std::size_t i = 0; i < polygon.size(); ++i) {
        const Point& c = polygon[i];
        const Point& d = polygon[(i + 1) % polygon.size()];
        best = std::min(
            best, segment_segment_distance(a, b, c, d));
        if (best <= kGeometryEpsilon) {
            return 0.0;
        }
    }
    return best;
}

double polygon_polygon_distance(
    const std::vector<Point>& a,
    const std::vector<Point>& b) {
    if (a.empty() || b.empty()) {
        return std::numeric_limits<double>::infinity();
    }
    if (point_in_polygon(a.front(), b) ||
        point_in_polygon(b.front(), a)) {
        return 0.0;
    }
    double best = std::numeric_limits<double>::infinity();
    for (std::size_t i = 0; i < a.size(); ++i) {
        const Point& a1 = a[i];
        const Point& a2 = a[(i + 1) % a.size()];
        for (std::size_t j = 0; j < b.size(); ++j) {
            const Point& b1 = b[j];
            const Point& b2 = b[(j + 1) % b.size()];
            best = std::min(
                best, segment_segment_distance(
                          a1, a2, b1, b2));
            if (best <= kGeometryEpsilon) {
                return 0.0;
            }
        }
    }
    return best;
}

bool point_in_complex_polygon(
    Point point,
    const std::vector<std::vector<Point>>& rings) {
    int winding = 0;
    for (const auto& ring : rings) {
        if (ring.size() < 3) {
            continue;
        }
        for (std::size_t i = 0; i < ring.size(); ++i) {
            const Point& a = ring[i];
            const Point& b = ring[(i + 1) % ring.size()];
            if (std::abs(cross(a, b, point)) <= 1e-8 &&
                on_segment(a, b, point)) {
                return true;
            }
            if (a.y <= point.y) {
                if (b.y > point.y &&
                    cross(a, b, point) > 1e-8) {
                    ++winding;
                }
            } else if (
                b.y <= point.y &&
                cross(a, b, point) < -1e-8) {
                --winding;
            }
        }
    }
    return winding != 0;
}

double point_rings_boundary_distance(
    Point point,
    const std::vector<std::vector<Point>>& rings) {
    double best = std::numeric_limits<double>::infinity();
    for (const auto& ring : rings) {
        if (ring.size() < 2) {
            continue;
        }
        for (std::size_t i = 0; i < ring.size(); ++i) {
            const Point& a = ring[i];
            const Point& b = ring[(i + 1) % ring.size()];
            best = std::min(
                best, point_segment_distance(point, a, b));
        }
    }
    return best;
}

double segment_rings_boundary_distance(
    Point start,
    Point end,
    const std::vector<std::vector<Point>>& rings) {
    double best = std::numeric_limits<double>::infinity();
    for (const auto& ring : rings) {
        if (ring.size() < 2) {
            continue;
        }
        for (std::size_t i = 0; i < ring.size(); ++i) {
            const Point& a = ring[i];
            const Point& b = ring[(i + 1) % ring.size()];
            best = std::min(
                best, segment_segment_distance(
                          start, end, a, b));
            if (best <= kGeometryEpsilon) {
                return 0.0;
            }
        }
    }
    return best;
}

double polygon_rings_boundary_distance(
    const std::vector<Point>& polygon,
    const std::vector<std::vector<Point>>& rings) {
    double best = std::numeric_limits<double>::infinity();
    if (polygon.empty()) {
        return best;
    }
    for (std::size_t i = 0; i < polygon.size(); ++i) {
        const Point& start = polygon[i];
        const Point& end =
            polygon[(i + 1) % polygon.size()];
        best = std::min(
            best,
            segment_rings_boundary_distance(
                start, end, rings));
        if (best <= kGeometryEpsilon) {
            return 0.0;
        }
    }
    return best;
}

double rings_boundary_distance(
    const std::vector<std::vector<Point>>& a,
    const std::vector<std::vector<Point>>& b) {
    struct BoundarySegment {
        Point start;
        Point end;
        double min_x = 0.0;
        double max_x = 0.0;
        double min_y = 0.0;
        double max_y = 0.0;
    };
    const auto collect_segments =
        [](const std::vector<std::vector<Point>>& rings) {
            std::vector<BoundarySegment> segments;
            for (const auto& ring : rings) {
                if (ring.size() < 2) {
                    continue;
                }
                for (std::size_t i = 0; i < ring.size(); ++i) {
                    const Point& start = ring[i];
                    const Point& end =
                        ring[(i + 1) % ring.size()];
                    segments.push_back({
                        start,
                        end,
                        std::min(start.x, end.x),
                        std::max(start.x, end.x),
                        std::min(start.y, end.y),
                        std::max(start.y, end.y),
                    });
                }
            }
            return segments;
        };
    const std::vector<BoundarySegment> first =
        collect_segments(a);
    std::vector<BoundarySegment> second =
        collect_segments(b);
    if (first.empty() || second.empty()) {
        return std::numeric_limits<double>::infinity();
    }
    std::sort(
        second.begin(), second.end(),
        [](const BoundarySegment& left,
           const BoundarySegment& right) {
            return left.max_x > right.max_x;
        });
    double best = std::numeric_limits<double>::infinity();
    for (const BoundarySegment& left : first) {
        for (std::size_t index = 0;
             index < second.size();
             ++index) {
            const BoundarySegment& right = second[index];
            if (std::isfinite(best) &&
                right.max_x < left.min_x - best) {
                break;
            }
            if (std::isfinite(best) &&
                (right.min_x > left.max_x + best ||
                 right.max_y < left.min_y - best ||
                 right.min_y > left.max_y + best)) {
                continue;
            }
            best = std::min(
                best, segment_segment_distance(
                          left.start, left.end,
                          right.start, right.end));
            if (best <= kGeometryEpsilon) {
                return 0.0;
            }
        }
    }
    return best;
}

bool ring_point_inside_polygon(
    const std::vector<std::vector<Point>>& rings,
    const std::vector<Point>& polygon) {
    for (const auto& ring : rings) {
        if (!ring.empty() &&
            point_in_polygon(ring.front(), polygon)) {
            return true;
        }
    }
    return false;
}

Bounds compute_bounds(const Shape& shape) {
    Bounds bounds{
        shape.center.x - shape.radius,
        shape.center.y - shape.radius,
        shape.center.x + shape.radius,
        shape.center.y + shape.radius,
    };
    if (shape.kind == ShapeKind::Capsule) {
        bounds.min_x = std::min(shape.a.x, shape.b.x) - shape.radius;
        bounds.max_x = std::max(shape.a.x, shape.b.x) + shape.radius;
        bounds.min_y = std::min(shape.a.y, shape.b.y) - shape.radius;
        bounds.max_y = std::max(shape.a.y, shape.b.y) + shape.radius;
    } else if (shape.kind == ShapeKind::CapsuleChain &&
               !shape.segments.empty()) {
        const Point& first_a = shape.segments.front().first;
        const Point& first_b = shape.segments.front().second;
        bounds.min_x =
            std::min(first_a.x, first_b.x) - shape.radius;
        bounds.max_x =
            std::max(first_a.x, first_b.x) + shape.radius;
        bounds.min_y =
            std::min(first_a.y, first_b.y) - shape.radius;
        bounds.max_y =
            std::max(first_a.y, first_b.y) + shape.radius;
        for (const auto& segment : shape.segments) {
            bounds.min_x = std::min(
                bounds.min_x,
                std::min(segment.first.x, segment.second.x) -
                    shape.radius);
            bounds.max_x = std::max(
                bounds.max_x,
                std::max(segment.first.x, segment.second.x) +
                    shape.radius);
            bounds.min_y = std::min(
                bounds.min_y,
                std::min(segment.first.y, segment.second.y) -
                    shape.radius);
            bounds.max_y = std::max(
                bounds.max_y,
                std::max(segment.first.y, segment.second.y) +
                    shape.radius);
        }
    } else if (shape.kind == ShapeKind::Pour &&
               !shape.rings.empty()) {
        bool initialized = false;
        for (const auto& ring : shape.rings) {
            for (const Point& point : ring) {
                if (!initialized) {
                    bounds = {
                        point.x, point.y,
                        point.x, point.y,
                    };
                    initialized = true;
                    continue;
                }
                bounds.min_x = std::min(bounds.min_x, point.x);
                bounds.max_x = std::max(bounds.max_x, point.x);
                bounds.min_y = std::min(bounds.min_y, point.y);
                bounds.max_y = std::max(bounds.max_y, point.y);
            }
        }
    } else if (shape.kind == ShapeKind::Polygon &&
               !shape.polygon.empty()) {
        bounds.min_x = shape.polygon.front().x;
        bounds.max_x = bounds.min_x;
        bounds.min_y = shape.polygon.front().y;
        bounds.max_y = bounds.min_y;
        for (const Point& point : shape.polygon) {
            bounds.min_x = std::min(bounds.min_x, point.x);
            bounds.max_x = std::max(bounds.max_x, point.x);
            bounds.min_y = std::min(bounds.min_y, point.y);
            bounds.max_y = std::max(bounds.max_y, point.y);
        }
    }
    return bounds;
}

Point rotate_point(Point local, Point center, double rotation_deg) {
    const double radians = rotation_deg * 3.14159265358979323846 / 180.0;
    const double cosine = std::cos(radians);
    const double sine = std::sin(radians);
    return {
        center.x + local.x * cosine - local.y * sine,
        center.y + local.x * sine + local.y * cosine,
    };
}

void build_rectangle_polygon(const ClearanceCopperObject& object,
                             std::vector<Point>* polygon) {
    const Point center{object.x_mil, object.y_mil};
    const double half_width = object.width_mil / 2.0;
    const double half_height = object.height_mil / 2.0;
    polygon->clear();
    polygon->push_back(rotate_point(
        {-half_width, -half_height}, center,
        object.rotation_deg));
    polygon->push_back(rotate_point(
        {half_width, -half_height}, center,
        object.rotation_deg));
    polygon->push_back(rotate_point(
        {half_width, half_height}, center,
        object.rotation_deg));
    polygon->push_back(rotate_point(
        {-half_width, half_height}, center,
        object.rotation_deg));
}

void build_rounded_rect_polygon(
    const ClearanceCopperObject& object,
    double corner_radius,
    std::vector<Point>* polygon) {
    constexpr int kSegmentsPerCorner = 8;
    const double half_width = object.width_mil / 2.0;
    const double half_height = object.height_mil / 2.0;
    const double inner_x = half_width - corner_radius;
    const double inner_y = half_height - corner_radius;
    const double corner_centers[4][2] = {
        {inner_x, inner_y},
        {-inner_x, inner_y},
        {-inner_x, -inner_y},
        {inner_x, -inner_y},
    };
    const double start_angles[4] = {
        0.0, kPi / 2.0, kPi, 3.0 * kPi / 2.0,
    };
    const double delta =
        (kPi / 2.0) / kSegmentsPerCorner;
    const double tangent_scale =
        1.0 / std::cos(delta / 2.0);
    const Point center{object.x_mil, object.y_mil};

    polygon->clear();
    for (int corner = 0; corner < 4; ++corner) {
        for (int segment = 0;
             segment < kSegmentsPerCorner;
             ++segment) {
            const double angle =
                start_angles[corner] +
                (segment + 0.5) * delta;
            const Point local{
                corner_centers[corner][0] +
                    corner_radius * tangent_scale *
                        std::cos(angle),
                corner_centers[corner][1] +
                    corner_radius * tangent_scale *
                        std::sin(angle),
            };
            polygon->push_back(rotate_point(
                local, center, object.rotation_deg));
        }
    }
}

bool make_pad_polygon(const ClearanceCopperObject& object,
                      std::vector<Point>* polygon,
                      std::string* quality) {
    const std::string shape = uppercase_ascii(object.pad_shape);
    const Point center{object.x_mil, object.y_mil};
    if (shape == "ELLIPSE") {
        if (object.width_mil <= 0.0 || object.height_mil <= 0.0) {
            return false;
        }
        if (std::abs(object.width_mil - object.height_mil) <=
            kGeometryEpsilon) {
            return false;
        }
        constexpr int kVertices = 24;
        const double a = object.width_mil / 2.0;
        const double b = object.height_mil / 2.0;
        const double step = 2.0 * 3.14159265358979323846 /
                            kVertices;
        polygon->clear();
        for (int i = 0; i < kVertices; ++i) {
            const double t1 = i * step;
            const double t2 = (i + 1) * step;
            const double sine_delta = std::sin(t2 - t1);
            const Point local{
                a * (std::sin(t2) - std::sin(t1)) /
                    sine_delta,
                b * (std::cos(t1) - std::cos(t2)) /
                    sine_delta,
            };
            polygon->push_back(
                rotate_point(local, center,
                             object.rotation_deg));
        }
        *quality =
            "conservative-circumscribed-pad-ellipse-24";
        return true;
    }
    return false;
}

bool make_shape(const ClearanceCopperObject& object,
                Shape* shape) {
    shape->polygon.clear();
    shape->segments.clear();
    shape->rings.clear();
    shape->radius = 0.0;
    shape->quality.clear();
    const std::string kind = uppercase_ascii(object.kind);

    if (kind == "VIA") {
        if (object.width_mil <= 0.0) {
            return false;
        }
        shape->kind = ShapeKind::Circle;
        shape->center = {object.x_mil, object.y_mil};
        shape->radius = object.width_mil / 2.0;
        shape->quality = "exact-via-circle";
    } else if (kind == "TRACK") {
        if (object.width_mil <= 0.0) {
            return false;
        }
        shape->kind = ShapeKind::Capsule;
        shape->a = {object.x_mil, object.y_mil};
        shape->b = {object.x2_mil, object.y2_mil};
        shape->center = {
            (object.x_mil + object.x2_mil) / 2.0,
            (object.y_mil + object.y2_mil) / 2.0,
        };
        shape->radius = object.width_mil / 2.0;
        shape->quality = "exact-track-capsule";
    } else if (kind == "ARC") {
        if (object.width_mil <= 0.0 ||
            std::abs(object.arc_angle_deg) <=
                kGeometryEpsilon ||
            std::abs(object.arc_angle_deg) >= 360.0 -
                kGeometryEpsilon) {
            return false;
        }
        const double chord_x =
            object.x2_mil - object.x_mil;
        const double chord_y =
            object.y2_mil - object.y_mil;
        const double chord_length =
            std::hypot(chord_x, chord_y);
        if (chord_length <= kGeometryEpsilon) {
            return false;
        }
        const double theta =
            object.arc_angle_deg * kPi / 180.0;
        const double half_theta = std::abs(theta) / 2.0;
        const double sine_half = std::sin(half_theta);
        if (sine_half <= kGeometryEpsilon) {
            return false;
        }
        const double radius =
            chord_length / (2.0 * sine_half);
        if (!std::isfinite(radius) || radius <= 0.0) {
            return false;
        }
        const Point midpoint{
            (object.x_mil + object.x2_mil) / 2.0,
            (object.y_mil + object.y2_mil) / 2.0,
        };
        const double direction =
            theta > 0.0 ? 1.0 : -1.0;
        const double offset =
            radius * std::cos(half_theta) * direction;
        const Point center{
            midpoint.x -
                chord_y / chord_length * offset,
            midpoint.y +
                chord_x / chord_length * offset,
        };
        const double start_angle = std::atan2(
            object.y_mil - center.y,
            object.x_mil - center.x);
        const double max_angle_step =
            std::min(
                2.0 * kPi / 180.0,
                2.0 * std::acos(std::clamp(
                    1.0 - 0.25 / radius,
                    -1.0, 1.0)));
        int segment_count = static_cast<int>(
            std::ceil(std::abs(theta) /
                      max_angle_step));
        segment_count = std::clamp(
            segment_count, 1, 720);
        const double step = theta / segment_count;
        const double sagitta =
            radius *
            (1.0 - std::cos(std::abs(step) / 2.0));
        Point previous{
            object.x_mil,
            object.y_mil,
        };
        for (int index = 1;
             index <= segment_count;
             ++index) {
            const double angle =
                start_angle + step * index;
            Point current{
                center.x + radius * std::cos(angle),
                center.y + radius * std::sin(angle),
            };
            if (index == segment_count) {
                current = {
                    object.x2_mil,
                    object.y2_mil,
                };
            }
            shape->segments.push_back(
                {previous, current});
            previous = current;
        }
        shape->kind = ShapeKind::CapsuleChain;
        shape->center = center;
        shape->radius =
            object.width_mil / 2.0 + sagitta;
        shape->quality =
            "conservative-arc-capsule-chain";
    } else if (kind == "POUR" || kind == "FILL") {
        if (object.stroke_width_mil > 0.0 &&
            !object.stroke_paths.empty()) {
            for (const auto& input_path :
                 object.stroke_paths) {
                std::vector<Point> path;
                for (const auto& input_point : input_path) {
                    if (!std::isfinite(input_point.x_mil) ||
                        !std::isfinite(input_point.y_mil)) {
                        continue;
                    }
                    const Point candidate{
                        input_point.x_mil,
                        input_point.y_mil,
                    };
                    if (path.empty() ||
                        distance(path.back(), candidate) >
                            kGeometryEpsilon) {
                        path.push_back(candidate);
                    }
                }
                for (std::size_t index = 1;
                     index < path.size(); ++index) {
                    shape->segments.push_back(
                        {path[index - 1], path[index]});
                }
            }
            if (shape->segments.empty()) {
                return false;
            }
            shape->kind = ShapeKind::CapsuleChain;
            shape->radius =
                object.stroke_width_mil / 2.0 + 1.0;
            shape->quality =
                object.geometry_quality.empty()
                    ? "conservative-sampled-copper-stroke-step-2mil"
                    : object.geometry_quality;
            shape->bounds = compute_bounds(*shape);
            return true;
        }
        for (const auto& input_ring :
             object.pour_rings) {
            std::vector<Point> ring;
            for (const auto& point : input_ring) {
                if (!std::isfinite(point.x_mil) ||
                    !std::isfinite(point.y_mil)) {
                    continue;
                }
                const Point candidate{
                    point.x_mil, point.y_mil,
                };
                if (ring.empty() ||
                    distance(ring.back(), candidate) >
                        kGeometryEpsilon) {
                    ring.push_back(candidate);
                }
            }
            if (ring.size() > 1 &&
                distance(ring.front(), ring.back()) <=
                    kGeometryEpsilon) {
                ring.pop_back();
            }
            if (ring.size() >= 3) {
                shape->rings.push_back(std::move(ring));
            }
        }
        if (shape->rings.empty()) {
            return false;
        }
        shape->kind = ShapeKind::Pour;
        shape->quality = !object.geometry_quality.empty()
            ? object.geometry_quality
            : (kind == "FILL"
                   ? "sampled-primitive-fill-boundary-step-2mil"
                   : "sampled-pour-boundary-step-2mil");
    } else if (kind == "PAD") {
        const std::string pad_shape =
            uppercase_ascii(object.pad_shape);
        shape->center = {object.x_mil, object.y_mil};
        if (pad_shape == "RECT") {
            if (object.width_mil <= 0.0 ||
                object.height_mil <= 0.0) {
                return false;
            }
            const double min_dimension = std::min(
                object.width_mil, object.height_mil);
            double round_ratio = object.pad_corner_round;
            if (!std::isfinite(round_ratio) ||
                round_ratio < 0.0) {
                round_ratio = 0.0;
            }
            round_ratio = std::min(round_ratio, 100.0);
            const double corner_radius =
                round_ratio * min_dimension / 200.0;
            if (corner_radius <= kGeometryEpsilon) {
                shape->kind = ShapeKind::Polygon;
                build_rectangle_polygon(
                    object, &shape->polygon);
                shape->quality =
                    "exact-oriented-pad-rect";
            } else if (
                corner_radius >=
                min_dimension / 2.0 -
                    kGeometryEpsilon) {
                if (std::abs(
                        object.width_mil -
                        object.height_mil) <=
                    kGeometryEpsilon) {
                    shape->kind = ShapeKind::Circle;
                    shape->radius =
                        object.width_mil / 2.0;
                    shape->quality =
                        "exact-pad-rounded-rect-circle";
                } else {
                    const bool horizontal =
                        object.width_mil >
                        object.height_mil;
                    const double major = horizontal
                        ? object.width_mil
                        : object.height_mil;
                    const double minor = horizontal
                        ? object.height_mil
                        : object.width_mil;
                    const double half_span =
                        (major - minor) / 2.0;
                    const Point offset = horizontal
                        ? Point{half_span, 0.0}
                        : Point{0.0, half_span};
                    shape->kind = ShapeKind::Capsule;
                    shape->a = rotate_point(
                        {-offset.x, -offset.y},
                        shape->center,
                        object.rotation_deg);
                    shape->b = rotate_point(
                        offset, shape->center,
                        object.rotation_deg);
                    shape->radius = minor / 2.0;
                    shape->quality =
                        "exact-pad-rounded-rect-capsule";
                }
            } else {
                shape->kind = ShapeKind::Polygon;
                build_rounded_rect_polygon(
                    object, corner_radius,
                    &shape->polygon);
                shape->quality =
                    "conservative-polygon-"
                    "pad-rounded-rect-32";
            }
        } else if (pad_shape == "ELLIPSE") {
            if (
                object.width_mil > 0.0 &&
                object.height_mil > 0.0 &&
                std::abs(object.width_mil - object.height_mil) <=
                    kGeometryEpsilon) {
                shape->kind = ShapeKind::Circle;
                shape->radius = object.width_mil / 2.0;
                shape->quality = "exact-pad-circle";
                shape->bounds = compute_bounds(*shape);
                return true;
            }
            shape->kind = ShapeKind::Polygon;
            if (!make_pad_polygon(
                    object, &shape->polygon,
                    &shape->quality)) {
                return false;
            }
        } else if (pad_shape == "OVAL") {
            if (object.width_mil <= 0.0 ||
                object.height_mil <= 0.0) {
                return false;
            }
            if (std::abs(object.width_mil - object.height_mil) <=
                kGeometryEpsilon) {
                shape->kind = ShapeKind::Circle;
                shape->radius = object.width_mil / 2.0;
                shape->quality = "exact-pad-circle";
            } else {
                const bool horizontal =
                    object.width_mil > object.height_mil;
                const double major = horizontal
                    ? object.width_mil : object.height_mil;
                const double minor = horizontal
                    ? object.height_mil : object.width_mil;
                const double half_span =
                    (major - minor) / 2.0;
                const Point offset = horizontal
                    ? Point{half_span, 0.0}
                    : Point{0.0, half_span};
                shape->kind = ShapeKind::Capsule;
                shape->a = rotate_point(
                    {-offset.x, -offset.y}, shape->center,
                    object.rotation_deg);
                shape->b = rotate_point(
                    offset, shape->center, object.rotation_deg);
                shape->radius = minor / 2.0;
                shape->quality = "exact-pad-obround";
            }
        } else if (pad_shape == "NGON") {
            if (object.width_mil <= 0.0) {
                return false;
            }
            shape->kind = ShapeKind::Circle;
            shape->radius = object.width_mil / 2.0;
            if (object.pad_sides > 2) {
                shape->quality =
                    "conservative-pad-regular-polygon-"
                    "circle-" +
                    std::to_string(object.pad_sides);
            } else {
                shape->quality =
                    "assumed-pad-ngon-circle";
            }
        } else {
            return false;
        }
    } else {
        return false;
    }
    shape->bounds = compute_bounds(*shape);
    return true;
}

double raw_pour_distance(
    const Shape& pour,
    const Shape& other) {
    if (other.kind == ShapeKind::Pour) {
        const double boundary =
            rings_boundary_distance(
                pour.rings, other.rings);
        if (boundary <= kGeometryEpsilon) {
            return 0.0;
        }
        for (const auto& ring : pour.rings) {
            if (!ring.empty() &&
                point_in_complex_polygon(
                    ring.front(), other.rings)) {
                return 0.0;
            }
        }
        for (const auto& ring : other.rings) {
            if (!ring.empty() &&
                point_in_complex_polygon(
                    ring.front(), pour.rings)) {
                return 0.0;
            }
        }
        return boundary;
    }
    if (other.kind == ShapeKind::Circle) {
        if (point_in_complex_polygon(
                other.center, pour.rings)) {
            return 0.0;
        }
        const double boundary =
            point_rings_boundary_distance(
                other.center, pour.rings);
        return boundary - other.radius;
    }
    if (other.kind == ShapeKind::Capsule) {
        if (point_in_complex_polygon(
                other.a, pour.rings) ||
            point_in_complex_polygon(
                other.b, pour.rings)) {
            return 0.0;
        }
        const double boundary =
            segment_rings_boundary_distance(
                other.a, other.b, pour.rings);
        return boundary - other.radius;
    }
    if (other.kind == ShapeKind::Polygon) {
        const double boundary =
            polygon_rings_boundary_distance(
                other.polygon, pour.rings);
        if (boundary <= kGeometryEpsilon) {
            return 0.0;
        }
        if (!other.polygon.empty() &&
            point_in_complex_polygon(
                other.polygon.front(), pour.rings)) {
            return 0.0;
        }
        if (ring_point_inside_polygon(
                pour.rings, other.polygon)) {
            return 0.0;
        }
        return boundary;
    }
    return std::numeric_limits<double>::infinity();
}

double raw_shape_distance(const Shape& a, const Shape& b) {
    if (a.kind == ShapeKind::CapsuleChain) {
        double best =
            std::numeric_limits<double>::infinity();
        for (const auto& segment : a.segments) {
            Shape child;
            child.kind = ShapeKind::Capsule;
            child.a = segment.first;
            child.b = segment.second;
            child.center = {
                (segment.first.x + segment.second.x) / 2.0,
                (segment.first.y + segment.second.y) / 2.0,
            };
            child.radius = a.radius;
            best = std::min(
                best, raw_shape_distance(child, b));
        }
        return best;
    }
    if (b.kind == ShapeKind::CapsuleChain) {
        double best =
            std::numeric_limits<double>::infinity();
        for (const auto& segment : b.segments) {
            Shape child;
            child.kind = ShapeKind::Capsule;
            child.a = segment.first;
            child.b = segment.second;
            child.center = {
                (segment.first.x + segment.second.x) / 2.0,
                (segment.first.y + segment.second.y) / 2.0,
            };
            child.radius = b.radius;
            best = std::min(
                best, raw_shape_distance(a, child));
        }
        return best;
    }
    if (a.kind == ShapeKind::Pour ||
        b.kind == ShapeKind::Pour) {
        return a.kind == ShapeKind::Pour
            ? raw_pour_distance(a, b)
            : raw_pour_distance(b, a);
    }
    if (a.kind == ShapeKind::Circle &&
        b.kind == ShapeKind::Circle) {
        return distance(a.center, b.center) -
               a.radius - b.radius;
    }
    if (a.kind == ShapeKind::Circle &&
        b.kind == ShapeKind::Capsule) {
        return point_segment_distance(
                   a.center, b.a, b.b) -
               a.radius - b.radius;
    }
    if (a.kind == ShapeKind::Capsule &&
        b.kind == ShapeKind::Circle) {
        return raw_shape_distance(b, a);
    }
    if (a.kind == ShapeKind::Capsule &&
        b.kind == ShapeKind::Capsule) {
        return segment_segment_distance(
                   a.a, a.b, b.a, b.b) -
               a.radius - b.radius;
    }
    if (a.kind == ShapeKind::Circle &&
        b.kind == ShapeKind::Polygon) {
        if (point_in_polygon(a.center, b.polygon)) {
            return 0.0;
        }
        return point_polygon_edge_distance(
                   a.center, b.polygon) -
               a.radius;
    }
    if (a.kind == ShapeKind::Polygon &&
        b.kind == ShapeKind::Circle) {
        return raw_shape_distance(b, a);
    }
    if (a.kind == ShapeKind::Capsule &&
        b.kind == ShapeKind::Polygon) {
        return segment_polygon_distance(
                   a.a, a.b, b.polygon) -
               a.radius;
    }
    if (a.kind == ShapeKind::Polygon &&
        b.kind == ShapeKind::Capsule) {
        return raw_shape_distance(b, a);
    }
    if (a.kind == ShapeKind::Polygon &&
        b.kind == ShapeKind::Polygon) {
        return polygon_polygon_distance(
            a.polygon, b.polygon);
    }
    return std::numeric_limits<double>::infinity();
}

double bounds_distance(const Bounds& a, const Bounds& b) {
    const double dx = std::max({
        a.min_x - b.max_x,
        b.min_x - a.max_x,
        0.0,
    });
    const double dy = std::max({
        a.min_y - b.max_y,
        b.min_y - a.max_y,
        0.0,
    });
    return std::hypot(dx, dy);
}

std::string combined_quality(
    const std::string& a,
    const std::string& b) {
    if (a.find("assumed-") == 0 || b.find("assumed-") == 0) {
        return "partially-assumed-2d-copper-edge";
    }
    if (a.find("sampled-") == 0 || b.find("sampled-") == 0) {
        return "sampled-2d-copper-edge";
    }
    if (a.find("conservative-") == 0 ||
        b.find("conservative-") == 0) {
        return "conservative-2d-copper-edge";
    }
    return "exact-2d-copper-edge";
}

ClearanceMeasurement measure_shapes(
    const Shape& shape_a,
    const Shape& shape_b) {
    const double raw_gap_mil =
        raw_shape_distance(shape_a, shape_b);
    if (!std::isfinite(raw_gap_mil)) {
        return {
            std::numeric_limits<double>::infinity(),
            false,
            "unsupported-copper-geometry",
            shape_a.quality,
            shape_b.quality,
        };
    }
    const bool overlap =
        raw_gap_mil <= kGeometryEpsilon;
    return {
        std::max(0.0, raw_gap_mil) * kMmPerMil,
        overlap,
        combined_quality(
            shape_a.quality, shape_b.quality),
        shape_a.quality,
        shape_b.quality,
    };
}

std::vector<std::string> pattern_list(
    const nlohmann::json& section,
    const char* key,
    const std::vector<std::string>& fallback) {
    if (!section.contains(key)) {
        return fallback;
    }
    if (!section[key].is_array()) {
        throw std::runtime_error(
            std::string("highLowVoltage.") + key +
            " must be an array");
    }
    std::vector<std::string> values;
    for (const auto& item : section[key]) {
        if (!item.is_string() ||
            item.get<std::string>().empty()) {
            throw std::runtime_error(
                std::string("highLowVoltage.") + key +
                " entries must be non-empty strings");
        }
        values.push_back(item.get<std::string>());
    }
    return values;
}

struct Cell {
    std::int64_t x = 0;
    std::int64_t y = 0;
    bool operator==(const Cell& other) const {
        return x == other.x && y == other.y;
    }
};

struct CellHash {
    std::size_t operator()(const Cell& cell) const {
        const auto x = static_cast<std::uint64_t>(
            static_cast<std::int64_t>(cell.x));
        const auto y = static_cast<std::uint64_t>(
            static_cast<std::int64_t>(cell.y));
        return std::hash<std::uint64_t>{}(
            x * 0x9e3779b97f4a7c15ULL ^
            (y + 0x9e3779b97f4a7c15ULL +
             (x << 6) + (x >> 2)));
    }
};

}  // namespace

HighLowVoltageConfig parse_high_low_voltage_config(
    const nlohmann::json& rules_config) {
    HighLowVoltageConfig config;
    if (!rules_config.is_object() ||
        !rules_config.contains("highLowVoltage")) {
        return config;
    }
    const nlohmann::json& section =
        rules_config["highLowVoltage"];
    if (!section.is_object()) {
        throw std::runtime_error(
            "highLowVoltage must be an object");
    }
    for (auto it = section.begin(); it != section.end(); ++it) {
        bool known = false;
        for (const char* key : {
                 "enabled",
                 "clearanceMm",
                 "layerMode",
                 "highVoltageNetPatterns",
                 "lowVoltageNetPatterns",
                 "excludedDesignatorPatterns",
                 "excludedComponentPatterns",
             }) {
            if (it.key() == key) {
                known = true;
                break;
            }
        }
        if (!known) {
            throw std::runtime_error(
                "unknown highLowVoltage key: " + it.key());
        }
    }
    if (section.contains("enabled")) {
        if (!section["enabled"].is_boolean()) {
            throw std::runtime_error(
                "highLowVoltage.enabled must be a boolean");
        }
        config.enabled = section["enabled"].get<bool>();
    }
    if (section.contains("clearanceMm")) {
        if (!section["clearanceMm"].is_number() ||
            !std::isfinite(
                section["clearanceMm"].get<double>())) {
            throw std::runtime_error(
                "highLowVoltage.clearanceMm must be a finite number");
        }
        const double clearance =
            section["clearanceMm"].get<double>();
        if (clearance <= 0.0 || clearance > 100.0) {
            throw std::runtime_error(
                "highLowVoltage.clearanceMm must be greater than 0 "
                "and at most 100");
        }
        config.clearance_mm = clearance;
    }
    if (section.contains("layerMode")) {
        if (!section["layerMode"].is_string()) {
            throw std::runtime_error(
                "highLowVoltage.layerMode must be a string");
        }
        const std::string layer_mode = lowercase_ascii(
            section["layerMode"].get<std::string>());
        if (layer_mode == "projected") {
            config.layer_mode =
                HighLowVoltageLayerMode::Projected;
        } else if (layer_mode == "same-layer") {
            config.layer_mode =
                HighLowVoltageLayerMode::SameLayer;
        } else {
            throw std::runtime_error(
                "highLowVoltage.layerMode must be projected or "
                "same-layer");
        }
    }
    config.high_voltage_net_patterns = pattern_list(
        section, "highVoltageNetPatterns",
        config.high_voltage_net_patterns);
    config.low_voltage_net_patterns = pattern_list(
        section, "lowVoltageNetPatterns",
        config.low_voltage_net_patterns);
    config.excluded_designator_patterns = pattern_list(
        section, "excludedDesignatorPatterns",
        config.excluded_designator_patterns);
    config.excluded_component_patterns = pattern_list(
        section, "excludedComponentPatterns",
        config.excluded_component_patterns);
    return config;
}

nlohmann::json high_low_voltage_config_json(
    const HighLowVoltageConfig& config) {
    return {
        {"enabled", config.enabled},
        {"clearanceMm", config.clearance_mm},
        {"layerMode", high_low_voltage_layer_mode_name(
                          config.layer_mode)},
        {"highVoltageNetPatterns",
         config.high_voltage_net_patterns},
        {"lowVoltageNetPatterns",
         config.low_voltage_net_patterns},
        {"excludedDesignatorPatterns",
         config.excluded_designator_patterns},
        {"excludedComponentPatterns",
         config.excluded_component_patterns},
    };
}

std::string high_low_voltage_layer_mode_name(
    HighLowVoltageLayerMode mode) {
    switch (mode) {
        case HighLowVoltageLayerMode::Projected:
            return "projected";
        case HighLowVoltageLayerMode::SameLayer:
            return "same-layer";
    }
    return "projected";
}

bool clearance_objects_share_layer(
    const HighLowVoltageConfig& config,
    const ClearanceCopperObject& a,
    const ClearanceCopperObject& b) {
    if (config.layer_mode ==
        HighLowVoltageLayerMode::Projected) {
        return true;
    }
    const auto all_layers = [](const std::string& raw_layer) {
        const std::string layer = uppercase_ascii(raw_layer);
        return layer.empty() || layer == "12" ||
               layer == "MULTI" ||
               layer == "MULTI-LAYER" ||
               layer == "MULTI_LAYER";
    };
    if (all_layers(a.layer) || all_layers(b.layer)) {
        return true;
    }
    return uppercase_ascii(a.layer) ==
           uppercase_ascii(b.layer);
}

bool wildcard_match_ci(const std::string& pattern,
                       const std::string& value) {
    const std::string upper_pattern = uppercase_ascii(pattern);
    const std::string upper_value = uppercase_ascii(value);
    std::size_t pattern_index = 0;
    std::size_t value_index = 0;
    std::size_t star_index = std::string::npos;
    std::size_t star_value_index = 0;

    while (value_index < upper_value.size()) {
        if (pattern_index < upper_pattern.size() &&
            (upper_pattern[pattern_index] == '?' ||
             upper_pattern[pattern_index] ==
                 upper_value[value_index])) {
            ++pattern_index;
            ++value_index;
        } else if (pattern_index < upper_pattern.size() &&
                   upper_pattern[pattern_index] == '*') {
            star_index = pattern_index++;
            star_value_index = value_index;
        } else if (star_index != std::string::npos) {
            pattern_index = star_index + 1;
            value_index = ++star_value_index;
        } else {
            return false;
        }
    }
    while (pattern_index < upper_pattern.size() &&
           upper_pattern[pattern_index] == '*') {
        ++pattern_index;
    }
    return pattern_index == upper_pattern.size();
}

VoltageDomain classify_voltage_domain(
    const HighLowVoltageConfig& config,
    const std::string& net) {
    if (!config.enabled || net.empty()) {
        return VoltageDomain::None;
    }
    for (const std::string& pattern :
         config.high_voltage_net_patterns) {
        if (wildcard_match_ci(pattern, net)) {
            return VoltageDomain::High;
        }
    }
    for (const std::string& pattern :
         config.low_voltage_net_patterns) {
        if (wildcard_match_ci(pattern, net)) {
            return VoltageDomain::Low;
        }
    }
    return VoltageDomain::None;
}

bool clearance_object_excluded(
    const HighLowVoltageConfig& config,
    const ClearanceCopperObject& object) {
    if (!object.designator.empty()) {
        for (const std::string& pattern :
             config.excluded_designator_patterns) {
            if (wildcard_match_ci(
                    pattern, object.designator)) {
                return true;
            }
        }
    }
    if (!object.component_name.empty()) {
        for (const std::string& pattern :
             config.excluded_component_patterns) {
            if (wildcard_match_ci(
                    pattern, object.component_name)) {
                return true;
            }
        }
    }
    return false;
}

ClearanceMeasurement measure_copper_clearance(
    const ClearanceCopperObject& a,
    const ClearanceCopperObject& b) {
    Shape shape_a;
    Shape shape_b;
    if (!make_shape(a, &shape_a) ||
        !make_shape(b, &shape_b)) {
        return {
            std::numeric_limits<double>::infinity(),
            false,
            "unsupported-copper-geometry",
            "",
            "",
        };
    }
    return measure_shapes(shape_a, shape_b);
}

HighLowVoltageEvaluation evaluate_high_low_voltage_clearance(
    const HighLowVoltageConfig& config,
    const std::vector<ClearanceCopperObject>& objects) {
    HighLowVoltageEvaluation result;
    if (!config.enabled) {
        return result;
    }
    const double threshold_mil =
        config.clearance_mm / kMmPerMil;
    const double cell_size_mil =
        std::max(threshold_mil, 1.0);

    struct Candidate {
        ClearanceCopperObject object;
        Shape shape;
    };
    std::vector<Candidate> high_candidates;
    std::vector<Candidate> low_candidates;

    for (const ClearanceCopperObject& object : objects) {
        const VoltageDomain domain =
            classify_voltage_domain(config, object.net);
        if (domain == VoltageDomain::None) {
            continue;
        }
        if (clearance_object_excluded(config, object)) {
            ++result.excluded_object_count;
            continue;
        }
        Shape shape;
        if (!make_shape(object, &shape)) {
            ++result.unsupported_object_count;
            continue;
        }
        if (domain == VoltageDomain::High) {
            ++result.high_object_count;
            high_candidates.push_back({object, std::move(shape)});
        } else {
            ++result.low_object_count;
            low_candidates.push_back({object, std::move(shape)});
        }
    }

    if (high_candidates.empty() || low_candidates.empty()) {
        return result;
    }

    std::unordered_map<Cell, std::vector<std::size_t>, CellHash>
        low_grid;
    const auto cell_coordinate = [cell_size_mil](double value) {
        return static_cast<std::int64_t>(
            std::floor(value / cell_size_mil));
    };
    for (std::size_t index = 0;
         index < low_candidates.size(); ++index) {
        const Bounds& bounds =
            low_candidates[index].shape.bounds;
        const std::int64_t min_x = cell_coordinate(
            bounds.min_x - threshold_mil);
        const std::int64_t max_x = cell_coordinate(
            bounds.max_x + threshold_mil);
        const std::int64_t min_y = cell_coordinate(
            bounds.min_y - threshold_mil);
        const std::int64_t max_y = cell_coordinate(
            bounds.max_y + threshold_mil);
        for (std::int64_t x = min_x; x <= max_x; ++x) {
            for (std::int64_t y = min_y; y <= max_y; ++y) {
                low_grid[{x, y}].push_back(index);
            }
        }
    }

    for (const Candidate& high : high_candidates) {
        const Bounds& bounds = high.shape.bounds;
        const std::int64_t min_x =
            cell_coordinate(bounds.min_x);
        const std::int64_t max_x =
            cell_coordinate(bounds.max_x);
        const std::int64_t min_y =
            cell_coordinate(bounds.min_y);
        const std::int64_t max_y =
            cell_coordinate(bounds.max_y);
        std::unordered_set<std::size_t> seen;
        for (std::int64_t x = min_x; x <= max_x; ++x) {
            for (std::int64_t y = min_y; y <= max_y; ++y) {
                const auto found = low_grid.find({x, y});
                if (found == low_grid.end()) {
                    continue;
                }
                for (std::size_t index : found->second) {
                    if (!seen.insert(index).second) {
                        continue;
                    }
                    const Candidate& low = low_candidates[index];
                    if (bounds_distance(
                            high.shape.bounds,
                            low.shape.bounds) >=
                        threshold_mil) {
                        continue;
                    }
                    if (!clearance_objects_share_layer(
                            config, high.object,
                            low.object)) {
                        ++result.layer_skipped_pairs;
                        continue;
                    }
                    ++result.analyzed_pairs;
                    const ClearanceMeasurement measurement =
                        measure_shapes(
                            high.shape, low.shape);
                    if (!std::isfinite(
                            measurement.edge_gap_mm) ||
                        measurement.edge_gap_mm +
                                1e-9 >=
                            config.clearance_mm) {
                        continue;
                    }
                    result.findings.push_back({
                        high.object,
                        low.object,
                        measurement,
                    });
                }
            }
        }
    }

    std::sort(
        result.findings.begin(),
        result.findings.end(),
        [](const HighLowVoltageFinding& left,
           const HighLowVoltageFinding& right) {
            if (std::abs(
                    left.measurement.edge_gap_mm -
                    right.measurement.edge_gap_mm) >
                1e-12) {
                return left.measurement.edge_gap_mm <
                       right.measurement.edge_gap_mm;
            }
            if (left.high.primitive_id !=
                right.high.primitive_id) {
                return left.high.primitive_id <
                       right.high.primitive_id;
            }
            return left.low.primitive_id <
                   right.low.primitive_id;
        });
    return result;
}

std::vector<HighLowVoltageGroup>
group_high_low_voltage_findings(
    const std::vector<HighLowVoltageFinding>& findings,
    std::size_t max_findings_per_group) {
    const auto finding_better = [](
                                    const HighLowVoltageFinding& left,
                                    const HighLowVoltageFinding& right) {
        if (std::abs(
                left.measurement.edge_gap_mm -
                right.measurement.edge_gap_mm) >
            1e-12) {
            return left.measurement.edge_gap_mm <
                   right.measurement.edge_gap_mm;
        }
        if (left.high.primitive_id !=
            right.high.primitive_id) {
            return left.high.primitive_id <
                   right.high.primitive_id;
        }
        if (left.low.primitive_id !=
            right.low.primitive_id) {
            return left.low.primitive_id <
                   right.low.primitive_id;
        }
        if (left.high.kind != right.high.kind) {
            return left.high.kind < right.high.kind;
        }
        return left.low.kind < right.low.kind;
    };

    std::map<std::pair<std::string, std::string>,
             HighLowVoltageGroup>
        grouped;
    for (const HighLowVoltageFinding& finding : findings) {
        const auto key = std::make_pair(
            finding.high.net, finding.low.net);
        auto [iterator, inserted] =
            grouped.try_emplace(key);
        HighLowVoltageGroup& group = iterator->second;
        if (inserted) {
            group.high_net = finding.high.net;
            group.low_net = finding.low.net;
            group.worst_measurement =
                finding.measurement;
        } else if (
            finding.measurement.edge_gap_mm <
            group.worst_measurement.edge_gap_mm) {
            group.worst_measurement =
                finding.measurement;
        }
        ++group.violation_count;
        if (finding.measurement.overlap) {
            ++group.overlap_count;
        }
        if (max_findings_per_group == 0) {
            continue;
        }
        if (group.worst_findings.size() <
            max_findings_per_group) {
            group.worst_findings.push_back(finding);
        } else {
            auto worst = std::max_element(
                group.worst_findings.begin(),
                group.worst_findings.end(),
                finding_better);
            if (worst != group.worst_findings.end() &&
                finding_better(finding, *worst)) {
                *worst = finding;
            }
        }
    }

    std::vector<HighLowVoltageGroup> groups;
    groups.reserve(grouped.size());
    for (auto& entry : grouped) {
        HighLowVoltageGroup& group = entry.second;
        std::sort(
            group.worst_findings.begin(),
            group.worst_findings.end(),
            finding_better);
        if (!group.worst_findings.empty()) {
            group.worst_measurement =
                group.worst_findings.front().measurement;
        }
        groups.push_back(std::move(group));
    }
    std::sort(
        groups.begin(), groups.end(),
        [](const HighLowVoltageGroup& left,
           const HighLowVoltageGroup& right) {
            if (std::abs(
                    left.worst_measurement.edge_gap_mm -
                    right.worst_measurement.edge_gap_mm) >
                1e-12) {
                return left.worst_measurement.edge_gap_mm <
                       right.worst_measurement.edge_gap_mm;
            }
            return std::tie(
                       left.high_net, left.low_net) <
                   std::tie(
                       right.high_net, right.low_net);
        });
    return groups;
}

}  // namespace eda_fixer
