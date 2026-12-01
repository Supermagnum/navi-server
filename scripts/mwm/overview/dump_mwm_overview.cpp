// Dump feature types, scale visibility and geometry size from one .mwm.
// Built only into the isolated overview generator tree.
//
// Usage:
//   dump_mwm_overview --mwm PATH --resources_path PATH [--out PATH|-]

#include "indexer/classificator.hpp"
#include "indexer/classificator_loader.hpp"
#include "indexer/feature.hpp"
#include "indexer/feature_data.hpp"
#include "indexer/feature_processor.hpp"
#include "indexer/feature_visibility.hpp"
#include "indexer/mwm_set.hpp"

#include "platform/local_country_file.hpp"
#include "platform/platform.hpp"

#include "geometry/mercator.hpp"

#include "base/logging.hpp"

#include "i18n/localisation.hpp"

#include <fstream>
#include <iostream>
#include <string>
#include <vector>

namespace
{
void PrintUsage()
{
  std::cerr << "Usage: dump_mwm_overview --mwm PATH --resources_path PATH [--out PATH]\n";
}

char const * GeomName(feature::GeomType g)
{
  switch (g)
  {
  case feature::GeomType::Point: return "point";
  case feature::GeomType::Line: return "line";
  case feature::GeomType::Area: return "area";
  default: return "undefined";
  }
}
}  // namespace

int main(int argc, char ** argv)
{
  std::string mwmPath;
  std::string resourcesPath;
  std::string outPath;

  for (int i = 1; i < argc; ++i)
  {
    std::string const arg = argv[i];
    auto need = [&](std::string & dst) {
      if (i + 1 >= argc)
      {
        PrintUsage();
        exit(2);
      }
      dst = argv[++i];
    };
    if (arg == "--mwm")
      need(mwmPath);
    else if (arg == "--resources_path")
      need(resourcesPath);
    else if (arg == "--out")
      need(outPath);
    else if (arg == "--help" || arg == "-h")
    {
      PrintUsage();
      return 0;
    }
    else
    {
      std::cerr << "unknown arg: " << arg << "\n";
      PrintUsage();
      return 2;
    }
  }

  if (mwmPath.empty() || resourcesPath.empty())
  {
    PrintUsage();
    return 2;
  }

  GetPlatform().SetResourceDir(resourcesPath);
  GetPlatform().SetWritableDirForTests(resourcesPath);
  classificator::Load();

  Classificator const & classifRef = classif();

  std::ostream * out = &std::cout;
  std::ofstream file;
  if (!outPath.empty() && outPath != "-")
  {
    file.open(outPath);
    if (!file)
    {
      std::cerr << "failed to open " << outPath << "\n";
      return 1;
    }
    out = &file;
  }

  size_t n = 0;
  feature::ForEachFeature(mwmPath, [&](FeatureType & ft, uint32_t id) {
    feature::TypesHolder types(ft);
    auto const rect = ft.GetLimitRectChecked();
    int const minScale = feature::GetMinDrawableScale(types, rect);
    auto const ll = mercator::ToLatLon(rect);

    std::string const name(ft.GetName(localisation::kDefaultNameIndex));

    size_t points = 0;
    size_t tris = 0;
    if (types.GetGeomType() == feature::GeomType::Area)
    {
      ft.ParseTriangles(FeatureType::BEST_GEOMETRY);
      tris = ft.GetTrgVerticesCount(FeatureType::BEST_GEOMETRY) / 3;
    }
    else
    {
      ft.ParseGeometry(FeatureType::BEST_GEOMETRY);
      points = ft.GetPointsCount();
    }

    *out << "{\"feature_id\":" << id << ",\"geom\":\"" << GeomName(types.GetGeomType())
         << "\",\"min_drawable_scale\":" << minScale << ",\"drawable_3\":"
         << (feature::IsDrawableForIndex(types, rect, 3) ? "true" : "false") << ",\"drawable_5\":"
         << (feature::IsDrawableForIndex(types, rect, 5) ? "true" : "false") << ",\"drawable_7\":"
         << (feature::IsDrawableForIndex(types, rect, 7) ? "true" : "false") << ",\"drawable_9\":"
         << (feature::IsDrawableForIndex(types, rect, 9) ? "true" : "false") << ",\"point_count\":"
         << points << ",\"triangle_count\":" << tris << ",\"name\":\"";
    for (char c : name)
    {
      if (c == '"' || c == '\\')
        *out << '\\';
      *out << c;
    }
    *out << "\",\"bbox\":[" << ll.minX() << "," << ll.minY() << "," << ll.maxX() << "," << ll.maxY()
         << "],\"types\":[";
    bool first = true;
    for (uint32_t t : types)
    {
      if (!first)
        *out << ",";
      first = false;
      *out << "\"" << classifRef.GetReadableObjectName(t) << "\"";
    }
    *out << "]}\n";
    ++n;
  });

  LOG(LINFO, ("dumped", n, "features from", mwmPath));
  return 0;
}
