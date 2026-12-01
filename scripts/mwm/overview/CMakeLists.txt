project(dump_mwm_overview)

set(SRC dump_mwm_overview.cpp)

omim_add_executable(${PROJECT_NAME} ${SRC})

target_link_libraries(${PROJECT_NAME}
  PRIVATE
    base
    coding
    geometry
    i18n
    indexer
    platform
    succinct
)
