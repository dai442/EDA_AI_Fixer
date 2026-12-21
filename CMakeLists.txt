cmake_minimum_required(VERSION 3.20)
project(EDA_AI_Fixer LANGUAGES CXX)

include(CTest)
find_package(Python3 REQUIRED COMPONENTS Interpreter)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

if(MSVC)
    add_compile_options(/utf-8)
endif()
set(CMAKE_CXX_EXTENSIONS OFF)

find_package(Threads REQUIRED)
find_package(OpenSSL REQUIRED)

# Legacy agent/test_api/test_llm prototypes are intentionally excluded
# from the default build. Only apply_plan may call EDA mutation APIs.
add_executable(inspect src/inspect.cpp src/eda_api.cpp)
target_include_directories(inspect PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src)
add_executable(set_value src/set_value.cpp src/eda_api.cpp)
target_include_directories(
  set_value
  PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src
)
add_executable(propose src/propose.cpp src/eda_api.cpp src/llm_provider.cpp)
target_include_directories(
  propose
  PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src
)
target_compile_definitions(
  propose
  PRIVATE CPPHTTPLIB_OPENSSL_SUPPORT
)
target_link_libraries(
  propose
  PRIVATE Threads::Threads OpenSSL::SSL OpenSSL::Crypto
)

add_executable(
  detect
  src/detect.cpp
  src/eda_api.cpp
  src/policy.cpp
  src/rules_config.cpp
  src/safety_clearance.cpp
  src/device_semantics.cpp
  src/diff_pair_semantics.cpp
)

add_executable(
  rename_designator
  src/rename_designator.cpp
  src/eda_api.cpp
)
target_include_directories(
  rename_designator
  PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src
)
add_executable(snapshot src/snapshot.cpp)
target_include_directories(
  snapshot
  PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src
)
target_link_libraries(snapshot PRIVATE OpenSSL::Crypto)
add_executable(
  decide
  src/decide.cpp
  src/llm_provider.cpp
  src/decision_validation.cpp
)
target_include_directories(
  decide
  PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src
)
target_compile_definitions(
  decide
  PRIVATE CPPHTTPLIB_OPENSSL_SUPPORT
)
target_link_libraries(
  decide
  PRIVATE Threads::Threads OpenSSL::SSL OpenSSL::Crypto
)

add_executable(eda-fixer src/cli.cpp)
add_executable(plan src/plan.cpp src/policy.cpp)
target_include_directories(
  plan
  PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src
)
add_executable(
  approve
  src/approve.cpp
  src/policy.cpp
  src/approval.cpp
)
target_include_directories(
  approve
  PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src
)
target_link_libraries(approve PRIVATE OpenSSL::Crypto)

add_executable(
  apply_plan
  src/apply_plan.cpp
  src/eda_api.cpp
  src/approval.cpp
  src/policy.cpp
)
target_include_directories(
  apply_plan
  PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src
)
target_link_libraries(apply_plan PRIVATE OpenSSL::Crypto)
add_executable(safe_run src/safe_run.cpp)
target_include_directories(
  safe_run
  PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src
)
add_executable(context src/context.cpp src/eda_api.cpp)
target_include_directories(
  context
  PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src
)

add_executable(
  visual_capture
  src/visual_capture.cpp
  src/eda_api.cpp
)
target_include_directories(
  visual_capture
  PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src
)
add_executable(run src/run.cpp)
target_include_directories(
  run
  PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src
)
add_executable(resume src/resume.cpp)
target_include_directories(
  resume
  PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src
)
add_executable(fix src/fix.cpp)
target_include_directories(
  fix
  PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src
)

add_executable(test_policy tests/test_policy.cpp src/policy.cpp)
target_include_directories(test_policy PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src)

add_test(NAME policy_gate COMMAND test_policy)

add_executable(
  test_safety_clearance
  tests/test_safety_clearance.cpp
  src/safety_clearance.cpp
)
target_include_directories(
  test_safety_clearance
  PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src
)
add_test(NAME safety_clearance COMMAND test_safety_clearance)
add_test(
  NAME plan_net_impact
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_plan_net_impact.py
          $<TARGET_FILE:plan>
)


add_test(
  NAME snapshot_project_file
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_snapshot_project_file.py
          $<TARGET_FILE:snapshot>
)
add_test(
  NAME circuit_breaker
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_circuit_breaker.py
          $<TARGET_FILE:safe_run>
)

add_test(
  NAME safe_run_rollback
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_safe_run_rollback.py
          $<TARGET_FILE:safe_run>
)
add_test(
  NAME web_localization
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_web_localization.py
)
add_test(
  NAME web_server_security
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_web_server_security.py
)
add_test(
  NAME studio_contract
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_studio_contract.py
)

add_test(
  NAME industrial_boundary_contract
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_industrial_boundary_contract.py
)

add_test(
  NAME industrial_baseline_contract
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_industrial_baseline_contract.py
)

add_test(
  NAME project_lock_contract
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_project_lock_contract.py
)

add_test(
  NAME web_project_lock_contract
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_web_project_lock_contract.py
)


add_test(
  NAME llm_model_config
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_llm_models.py
          $<TARGET_FILE:propose>
)


add_test(
  NAME detect_all_merge
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_detect_all_merge.py
          ${CMAKE_CURRENT_SOURCE_DIR}/scripts/detect_all.py
)

add_test(
  NAME detect_all_headless_contract
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_detect_all_headless_contract.py
)
add_test(
  NAME main_pipeline_contract
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_main_pipeline_contract.py
)

add_test(
  NAME project_component_metadata
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_project_component_metadata.py
          ${CMAKE_CURRENT_SOURCE_DIR}/scripts/detect_all.py
)


add_executable(test_rules_config tests/test_rules_config.cpp src/rules_config.cpp)
target_include_directories(test_rules_config PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src)
add_test(NAME rules_config COMMAND test_rules_config)


add_executable(test_device_semantics tests/test_device_semantics.cpp src/device_semantics.cpp)
target_include_directories(test_device_semantics PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src)
add_test(NAME device_semantics COMMAND test_device_semantics)


add_executable(
  test_diff_pair_semantics
  tests/test_diff_pair_semantics.cpp
  src/diff_pair_semantics.cpp
)
target_include_directories(
  test_diff_pair_semantics
  PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src
)
add_test(NAME diff_pair_semantics COMMAND test_diff_pair_semantics)


add_executable(
  test_decision_validation
  tests/test_decision_validation.cpp
  src/decision_validation.cpp
)
target_include_directories(
  test_decision_validation
  PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src
)
add_test(NAME decision_validation COMMAND test_decision_validation)


add_test(
  NAME decide_model_list
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_decide_models.py
          $<TARGET_FILE:decide>
)


add_test(
  NAME decide_selection_validation
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_decide_selection.py
          $<TARGET_FILE:decide>
)


add_test(
  NAME safe_run_group_reduction
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_safe_run_group_reduction.py
          $<TARGET_FILE:safe_run>
)


add_test(
  NAME apply_plan_source_contract
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_apply_plan_source_contract.py
          ${CMAKE_CURRENT_SOURCE_DIR}/src/apply_plan.cpp
)

add_test(
  NAME agent_context
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_agent_context.py
)

add_test(
  NAME decide_context
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_decide_context.py
          $<TARGET_FILE:decide>
)

add_test(
  NAME web_agent_context
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_web_agent_context.py
)

add_test(
  NAME local_env
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_local_env.py
)

add_test(
  NAME app_update
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_app_update.py
)

add_test(
  NAME update_manager
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_update_manager.py
)

add_test(
  NAME update_installer
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_update_installer.py
)

add_test(
  NAME agent_plan
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_agent_plan.py
)

add_test(
  NAME agent_reflection
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_agent_reflection.py
)

add_test(
  NAME decide_reflection
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_decide_reflection.py
          $<TARGET_FILE:decide>
)

add_test(
  NAME decide_visual
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_decide_visual.py
          $<TARGET_FILE:decide>
)

add_test(
  NAME mutation_control_plane
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_mutation_runner.py
          $<TARGET_FILE:plan>
          $<TARGET_FILE:snapshot>
)

add_test(
  NAME mutation_project_contract
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_eprj3_mutation_runner.py
)

add_test(
  NAME repair_evaluation_contract
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_repair_evaluation.py
)

add_test(
  NAME plan_project_designators
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_plan_project_designators.py
          $<TARGET_FILE:plan>
)

add_test(
  NAME detect_project_designators
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_detect_all_project_designators.py
          ${CMAKE_CURRENT_SOURCE_DIR}/scripts/detect_all.py
)

add_test(
  NAME safety_reference_contract
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_safety_reference_runner.py
)

add_test(
  NAME eight_layer_contract
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_eight_layer_contract.py
)

add_test(
  NAME safety_chain_contract
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_safety_chain_contract.py
          $<TARGET_FILE:propose>
          $<TARGET_FILE:set_value>
          $<TARGET_FILE:rename_designator>
)

add_executable(test_eda_cli tests/test_eda_cli.cpp)
target_include_directories(
  test_eda_cli
  PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src
)

add_test(
  NAME eda_cli_resolution
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_eda_cli_resolution.py
          $<TARGET_FILE:test_eda_cli>
)

add_test(
  NAME detect_safety_contract
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_detect_safety_contract.py
)

add_test(
  NAME security_metrics
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_security_metrics.py
          $<TARGET_FILE:fix>
)

add_test(
  NAME visual_capture_contract
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_visual_capture_contract.py
)

find_package(Threads REQUIRED)
add_executable(test_project_lock tests/test_project_lock.cpp)
target_include_directories(test_project_lock PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src)
target_link_libraries(test_project_lock PRIVATE Threads::Threads)
add_test(NAME project_lock_cpp COMMAND test_project_lock)

add_test(
  NAME cli_project_lock_contract
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_cli_project_lock_contract.py
)

add_test(
  NAME job_store_contract
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_job_store_contract.py
)

add_test(
  NAME job_worker_contract
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_job_worker_contract.py
)

add_test(
  NAME web_detect_jobs_contract
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_web_detect_jobs_contract.py
)

add_test(
  NAME snapshot_fingerprint_contract
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_snapshot_fingerprint_contract.py
          $<TARGET_FILE:snapshot>
)

add_test(
  NAME safe_run_recovery
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_safe_run_recovery.py
          $<TARGET_FILE:safe_run>
)

add_test(
  NAME fix_rollback_guard
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_fix_rollback_guard.py
          $<TARGET_FILE:fix>
)

add_test(
  NAME safe_run_cold_verify
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_safe_run_cold_verify.py
          $<TARGET_FILE:safe_run>
)

add_test(
  NAME safe_run_fault_injection
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_safe_run_fault_injection.py
          $<TARGET_FILE:safe_run>
)

add_test(
  NAME latest_detect_job_contract
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_latest_detect_job_contract.py
)

add_test(
  NAME studio_academic_contract
  COMMAND ${Python3_EXECUTABLE}
          ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_studio_academic_contract.py
)

file(READ "${CMAKE_CURRENT_SOURCE_DIR}/VERSION" EDA_FIXER_VERSION)
string(STRIP "${EDA_FIXER_VERSION}" EDA_FIXER_VERSION)
set_property(
    DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS
    "${CMAKE_CURRENT_SOURCE_DIR}/VERSION"
)
add_executable(
    studio-launcher
    src/studio_launcher.cpp
    src/studio_desktop.cpp
    src/studio_updater.cpp
)
target_link_libraries(studio-launcher PRIVATE Threads::Threads)
target_compile_definitions(
    studio-launcher
    PRIVATE EDA_FIXER_VERSION="${EDA_FIXER_VERSION}"
)
if(WIN32)
    set(EDA_FIXER_WEBVIEW2_DIR "D:/deps/webview2" CACHE PATH "WebView2 SDK directory")
    set(EDA_FIXER_WEBVIEW2_INCLUDE "${EDA_FIXER_WEBVIEW2_DIR}/include")
    set(EDA_FIXER_WEBVIEW2_LIB "${EDA_FIXER_WEBVIEW2_DIR}/lib/x64/WebView2LoaderStatic.lib")
    if(NOT EXISTS "${EDA_FIXER_WEBVIEW2_INCLUDE}/WebView2.h" OR NOT EXISTS "${EDA_FIXER_WEBVIEW2_LIB}")
        message(FATAL_ERROR "WebView2 SDK not found. Run packaging/windows/ensure_webview2.ps1")
    endif()
    target_include_directories(studio-launcher PRIVATE "${EDA_FIXER_WEBVIEW2_INCLUDE}")
    target_link_libraries(studio-launcher PRIVATE "${EDA_FIXER_WEBVIEW2_LIB}" version)
    target_compile_definitions(studio-launcher PRIVATE EDA_WEBVIEW2_DESKTOP=1 UNICODE _UNICODE)
    target_compile_options(studio-launcher PRIVATE $<$<CXX_COMPILER_ID:MSVC>:/utf-8>)
    set_target_properties(studio-launcher PROPERTIES WIN32_EXECUTABLE TRUE)
    set_target_properties(
        studio-launcher
        PROPERTIES OUTPUT_NAME "EDA-AI-Fixer"
    )
endif()

add_test(
    NAME contracts_contract
    COMMAND ${Python3_EXECUTABLE}
            ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_contracts.py
)

add_test(
    NAME agent_tools_contract
    COMMAND ${Python3_EXECUTABLE}
            ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_agent_tools.py
)

add_test(
    NAME agent_orchestrator_contract
    COMMAND ${Python3_EXECUTABLE}
            ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_agent_orchestrator.py
)
