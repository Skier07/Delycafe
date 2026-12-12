import java.util.Properties

plugins {
    id("com.android.application")
    id("kotlin-android")
    // The Flutter Gradle Plugin must be applied after the Android and Kotlin Gradle plugins.
    id("dev.flutter.flutter-gradle-plugin")
}

val rustoreProject = providers.gradleProperty("rustorePushProject").orNull.orEmpty().trim()
val playDir = File(System.getProperty("user.home"), ".android/delycafe-googleplay")
val signingDirs = mapOf("rustore" to rootDir, "googleplay" to playDir)
val keys = signingDirs.mapValues { (_, dir) ->
    Properties().apply {
        val keyFile = dir.resolve("key.properties")
        if (keyFile.isFile) keyFile.inputStream().use { load(it) }
    }
}.filterValues { props ->
    listOf("storeFile", "storePassword", "keyAlias", "keyPassword")
        .all { !props.getProperty(it).isNullOrBlank() }
}
val allowDebugSigning = providers.gradleProperty("allowDebugSigning").orNull == "true"
val firebaseFiles = signingDirs.keys.associateWith { file("src/$it/google-services.json") }
if (firebaseFiles.values.any { it.isFile }) apply(plugin = "com.google.gms.google-services")

// Allow local debug runs without FCM, but require the correct file for each release.
tasks.configureEach {
    if (name.endsWith("GoogleServices")) {
        val config = firebaseFiles.entries.firstOrNull { name.startsWith("process" + it.key, true) }
        if (config != null && !config.value.isFile) enabled = false
    }
}
gradle.taskGraph.whenReady {
    for ((store, dir) in signingDirs) {
        // Flutter can schedule preBuild for both stores even for a single APK.
        val releaseTasks = listOf("assemble", "bundle", "package").map { "$it${store}Release" }
        if (allTasks.none { task -> task.project == project &&
                releaseTasks.any { task.name.equals(it, ignoreCase = true) } }) continue
        if (store !in keys && !(store == "rustore" && allowDebugSigning)) {
            throw GradleException("Missing signing settings: " + dir.resolve("key.properties"))
        }
        if (store == "rustore" && rustoreProject.isBlank()) {
            throw GradleException("Set rustorePushProject in the user gradle.properties")
        }
        val config = firebaseFiles.getValue(store)
        if (!config.isFile) throw GradleException("Missing Firebase configuration: $config")
    }
}

android {
    buildFeatures { buildConfig = true }
    namespace = "com.example.delycafe"
    compileSdk = flutter.compileSdkVersion
    ndkVersion = flutter.ndkVersion

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    defaultConfig {
        applicationId = "com.example.delycafe"
        // You can update the following values to match your application needs.
        // For more information, see: https://flutter.dev/to/review-gradle-config.
        minSdk = flutter.minSdkVersion
        targetSdk = flutter.targetSdkVersion
        versionCode = flutter.versionCode
        versionName = flutter.versionName
    }

    signingConfigs {
        keys.forEach { (store, props) ->
            create(store + "Release") {
                storeFile = signingDirs.getValue(store).resolve(props.getProperty("storeFile"))
                storePassword = props.getProperty("storePassword")
                keyAlias = props.getProperty("keyAlias")
                keyPassword = props.getProperty("keyPassword")
            }
        }
    }

    flavorDimensions += "store"
    productFlavors {
        create("rustore") {
            dimension = "store"
            applicationId = "com.example.delycafe"
            signingConfig = signingConfigs.findByName("rustoreRelease")
                ?: if (allowDebugSigning) signingConfigs.getByName("debug") else null
            manifestPlaceholders["rustorePushProject"] = rustoreProject.ifEmpty { "disabled" }
            buildConfigField("boolean", "HAS_FIREBASE", firebaseFiles.getValue("rustore").isFile.toString())
        }
        create("googleplay") {
            dimension = "store"
            applicationId = "com.ver.delycafe"
            signingConfig = signingConfigs.findByName("googleplayRelease")
            buildConfigField("boolean", "HAS_FIREBASE", firebaseFiles.getValue("googleplay").isFile.toString())
        }
    }
}

kotlin {
    compilerOptions {
        jvmTarget = org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17
    }
}

dependencies {
    add("rustoreImplementation", "ru.rustore.sdk:pushclient:7.2.0")
}

flutter {
    source = "../.."
}
