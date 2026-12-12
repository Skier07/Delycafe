import java.util.Properties

plugins {
    id("com.android.application")
    id("kotlin-android")
    // The Flutter Gradle Plugin must be applied after the Android and Kotlin Gradle plugins.
    id("dev.flutter.flutter-gradle-plugin")
}

val rustoreProject = providers.gradleProperty("rustorePushProject").orNull.orEmpty().trim()
val hasFirebase = file("google-services.json").isFile
if (hasFirebase) apply(plugin = "com.google.gms.google-services")

val releaseKeys = Properties().apply {
    val keyFile = rootProject.file("key.properties")
    if (keyFile.exists()) keyFile.inputStream().use { load(it) }
}
val hasReleaseKeys = listOf("storeFile", "storePassword", "keyAlias", "keyPassword")
    .all { !releaseKeys.getProperty(it).isNullOrBlank() }
val allowDebugSigning = providers.gradleProperty("allowDebugSigning").orNull == "true"

gradle.taskGraph.whenReady {
    if (allTasks.any { it.project == project && it.name.contains("Release") } &&
        !hasReleaseKeys && !allowDebugSigning) {
        throw GradleException("Release signing is required. Configure android/key.properties. " +
            "For an explicitly authorized local test only, use -PallowDebugSigning=true.")
    }
}

android {
    buildFeatures { buildConfig = true }
    sourceSets.getByName("main").java.srcDir(
        if (rustoreProject.isEmpty()) "src/plain/kotlin" else "src/rustore/kotlin"
    )
    namespace = "com.example.delycafe"
    compileSdk = flutter.compileSdkVersion
    ndkVersion = flutter.ndkVersion

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    defaultConfig {
        buildConfigField("boolean", "HAS_FIREBASE", hasFirebase.toString())
        manifestPlaceholders["rustorePushProject"] = rustoreProject.ifEmpty { "disabled" }
        manifestPlaceholders["rustoreEnabled"] = rustoreProject.isNotEmpty().toString()
        applicationId = "com.example.delycafe"
        // You can update the following values to match your application needs.
        // For more information, see: https://flutter.dev/to/review-gradle-config.
        minSdk = flutter.minSdkVersion
        targetSdk = flutter.targetSdkVersion
        versionCode = flutter.versionCode
        versionName = flutter.versionName
    }

    signingConfigs {
        if (hasReleaseKeys) {
            create("release") {
                storeFile = rootProject.file(releaseKeys.getProperty("storeFile"))
                storePassword = releaseKeys.getProperty("storePassword")
                keyAlias = releaseKeys.getProperty("keyAlias")
                keyPassword = releaseKeys.getProperty("keyPassword")
            }
        }
    }

    buildTypes {
        release {
            signingConfig = if (hasReleaseKeys) signingConfigs.getByName("release")
                else if (allowDebugSigning) signingConfigs.getByName("debug") else null
        }
    }
}

kotlin {
    compilerOptions {
        jvmTarget = org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17
    }
}

dependencies {
    if (rustoreProject.isNotEmpty()) implementation("ru.rustore.sdk:pushclient:7.2.0")
}

flutter {
    source = "../.."
}
